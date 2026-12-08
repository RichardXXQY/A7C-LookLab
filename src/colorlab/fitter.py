"""Native-first 4-stage perceptual CIEDE2000 + FISTA Laplacian fitter for Sony ILCE-7C BIONZ X (MIT).

Algorithmic architecture:
1. Stratified train / validation RGB cohort (Halton low-discrepancy + 9x9x9 lattice + neutral ramp).
2. Stage 1-3 joint optimization: scipy.optimize.least_squares (soft_l1) minimizing weighted CIEDE2000
   over matrix[9] + Sony coef[8] + 18-knot softmax monotonic gamma96 (with optional monochrome mode).
3. Stage 4 5x9x9 YCbCr residual grid: FISTA accelerated projected least squares with 3D graph
   Laplacian smoothness regularization (adapted from MIT R5ColorLab residual_grid.py) + dark/neutral
   chroma clamping to prevent shadow color noise.
4. Quantized integer validation gate & 1-round alternating joint polish.
"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
from scipy.optimize import least_squares

from .bionz_x_model import (
    CHROMA_IDENTITY,
    GAMMA96_AXIS,
    M_RGB_TO_YCBCR,
    M_YCBCR_TO_RGB,
    STOCK_GAMMA96,
    apply_grid405,
    forward_bionz_x,
    grid_trilinear_stencil,
    pack_grid_logical,
)
from .color_math import ciede2000, delta_e2000_srgb, srgb_to_lab
from .lut_io import LookSlot

# 18 knot indices spanning 0..95 for smooth monotonic gamma parameterization
GAMMA_KNOT_IDX = np.array(
    [0, 4, 8, 12, 16, 22, 28, 34, 40, 46, 52, 58, 64, 70, 76, 82, 88, 95],
    dtype=np.int32,
)
GAMMA_KNOT_X = GAMMA96_AXIS[GAMMA_KNOT_IDX]


@dataclass
class FitMetrics:
    baseline_mean_de00: float
    stage3_mean_de00: float
    stage3_p95_de00: float
    stage4_mean_de00: float
    stage4_p95_de00: float
    stage4_max_de00: float
    monochrome: bool


@dataclass
class FitResult:
    slot: LookSlot
    deltas_logical: np.ndarray
    train_metrics: FitMetrics
    val_metrics: FitMetrics


def _halton(n: int, base: int) -> np.ndarray:
    out = np.empty(n, dtype=np.float64)
    for i in range(n):
        f = 1.0
        r = 0.0
        idx = i + 1
        while idx > 0:
            f /= base
            r += f * (idx % base)
            idx //= base
        out[i] = r
    return out


def make_cohorts(n_train: int = 1200, n_val: int = 800) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate stratified (train_rgb, train_weights, val_rgb) with strict train/val separation."""
    # Train: 9x9x9 interior+boundary lattice (729) + Halton samples + 65-step neutral ramp
    lin9 = np.linspace(0.0, 1.0, 9)
    r, g, b = np.meshgrid(lin9, lin9, lin9, indexing="ij")
    lat = np.stack([r.ravel(), g.ravel(), b.ravel()], axis=-1)
    h_tot = n_train + n_val
    hal = np.stack([_halton(h_tot, 2), _halton(h_tot, 3), _halton(h_tot, 5)], axis=-1)
    gray = np.repeat(np.linspace(0.0, 1.0, 65)[:, None], 3, axis=1)

    train_rgb = np.vstack([lat, hal[:n_train], gray])
    w_lat = np.ones(len(lat), dtype=np.float64)
    w_hal = np.ones(n_train, dtype=np.float64)
    w_gray = np.full(len(gray), 2.5, dtype=np.float64)  # anchor neutral axis tightly
    train_w = np.concatenate([w_lat, w_hal, w_gray])

    val_rgb = np.vstack([hal[n_train:], np.repeat(np.linspace(0.02, 0.98, 33)[:, None], 3, axis=1)])
    return train_rgb, train_w, val_rgb


def _softmax_gamma96(logits17: np.ndarray, black_lift: float, white_ceil: float) -> np.ndarray:
    """Strictly monotonic 96-point 10-bit gamma curve from 17 unconstrained logits + black/white endpoints."""
    z = logits17 - np.max(logits17)
    inc = np.exp(np.clip(z, -20.0, 20.0))
    inc /= np.sum(inc)
    knots_y = np.empty(18, dtype=np.float64)
    knots_y[0] = black_lift
    knots_y[1:] = black_lift + (white_ceil - black_lift) * np.cumsum(inc)
    g96 = np.interp(GAMMA96_AXIS, GAMMA_KNOT_X, knots_y)
    return np.clip(g96 * 1023.0, 0.0, 1023.0)


def _quantize_gamma96(g96: np.ndarray) -> list[int]:
    q = np.clip(np.rint(g96), 0, 1023).astype(np.int32)
    q = np.maximum.accumulate(q)
    return [int(x) for x in q.tolist()]


def _graph_laplacian_405() -> np.ndarray:
    L = np.zeros((405, 405), dtype=np.float64)
    for y in range(5):
        for u in range(9):
            for v in range(9):
                a = y * 81 + u * 9 + v
                if y < 4:
                    b = a + 81
                    L[a, a] += 1.0; L[b, b] += 1.0; L[a, b] -= 1.0; L[b, a] -= 1.0
                if u < 8:
                    b = a + 9
                    L[a, a] += 1.0; L[b, b] += 1.0; L[a, b] -= 1.0; L[b, a] -= 1.0
                if v < 8:
                    b = a + 1
                    L[a, a] += 1.0; L[b, b] += 1.0; L[a, b] -= 1.0; L[b, a] -= 1.0
    return L


LAPLACIAN_405 = _graph_laplacian_405()


def _fit_grid_fista(
    base_rgb: np.ndarray,
    target_rgb: np.ndarray,
    weights: np.ndarray,
    smooth_lambda: float = 0.08,
    ridge_lambda: float = 0.002,
    iterations: int = 350,
    dark_chroma_clamp: bool = True,
    luma_only: bool = False,
) -> np.ndarray:
    """Bounded FISTA solver for logical (405, 3) signed 7-bit YCbCr residual grid (MIT)."""
    ids, wts = grid_trilinear_stencil(base_rgb)
    ycc_base = base_rgb @ M_RGB_TO_YCBCR.T
    ycc_tgt = target_rgb @ M_RGB_TO_YCBCR.T
    # Target delta in 1/256 hardware units -> [-64, 63]
    diff = (ycc_tgt - ycc_base) * 256.0
    sw = weights / np.mean(weights)

    H = np.zeros((405, 405), dtype=np.float64)
    rhs = np.zeros((405, 3), dtype=np.float64)
    for i in range(8):
        wi = wts[:, i] * sw
        np.add.at(rhs, ids[:, i], wi[:, None] * diff)
        for j in range(8):
            np.add.at(H, (ids[:, i], ids[:, j]), wi * wts[:, j])
    H /= len(base_rgb)
    rhs /= len(base_rgb)

    # Regularize with 3D Laplacian smoothness + gentle L2 ridge to keep grid small & artifact-free
    A = H + (smooth_lambda / 405.0) * LAPLACIAN_405 + ridge_lambda * np.eye(405)
    # Extra dark-luma (y==0) & neutral-center (cb=4, cr=4) stability
    for idx in range(81):
        A[idx, idx] += 0.02
    for y in range(5):
        c_idx = y * 81 + 4 * 9 + 4
        A[c_idx, c_idx] += 0.01

    lip = float(np.max(np.sum(np.abs(A), axis=1))) + 1e-9
    step = 1.0 / lip

    lo = np.full((405, 3), -64.0, dtype=np.float64)
    hi = np.full((405, 3), 63.0, dtype=np.float64)
    if luma_only:
        # Strict zero-chroma monochrome: lock dCb = dCr = 0 on every node
        lo[:, 1:] = 0.0
        hi[:, 1:] = 0.0
    elif dark_chroma_clamp:
        # Clamp extreme dark Y=0 chroma deltas to prevent shadow chroma noise
        lo[:81, 1:] = -6.0
        hi[:81, 1:] = 6.0

    x = np.zeros((405, 3), dtype=np.float64)
    z = x.copy()
    t = 1.0
    for _ in range(iterations):
        grad = A @ z - rhs
        x_next = np.clip(z - step * grad, lo, hi)
        t_next = 0.5 * (1.0 + np.sqrt(1.0 + 4.0 * t * t))
        z = x_next + ((t - 1.0) / t_next) * (x_next - x)
        x = x_next
        t = t_next

    return np.clip(np.rint(x), -64, 63).astype(np.int32)


def _init_gamma_logits() -> np.ndarray:
    y = STOCK_GAMMA96[GAMMA_KNOT_IDX] / 1023.0
    dy = np.maximum(np.diff(y), 1e-4)
    return np.log(dy / np.sum(dy))


def _fit_native_3stage(
    train_rgb: np.ndarray,
    train_lab: np.ndarray,
    train_w: np.ndarray,
    monochrome: bool,
    fixed_deltas: np.ndarray | None = None,
    max_nfev: int = 120,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Jointly optimize matrix[9] + coef[8] + monotonic gamma96 under weighted CIEDE2000."""
    init_logits = _init_gamma_logits()
    if monochrome:
        # Monochrome: 3 luma weights (replicated across 3 rows) + 17 gamma logits + black + white = 22 params
        x0 = np.concatenate([[0.299, 0.587, 0.114], init_logits, [0.0, 1.0]])
        lb = np.concatenate([[-0.5, -0.5, -0.5], np.full(17, -10.0), [0.0, 0.70]])
        ub = np.concatenate([[1.5, 1.5, 1.5], np.full(17, 10.0), [0.25, 1.0]])

        def unpack(p):
            w = p[:3] * 1024.0
            mat = np.tile(w, 3)
            coef = np.array([0, 0, 0, 0, 0, 0, 0, 0], dtype=np.float64)
            g96 = _softmax_gamma96(p[3:20], p[20], p[21])
            return mat, coef, g96
    else:
        # Color: 9 matrix + 8 coef + 17 gamma logits + black + white = 36 params
        x0 = np.concatenate(
            [
                np.eye(3).ravel() * 1024.0,
                CHROMA_IDENTITY.astype(np.float64),
                init_logits,
                [0.0, 1.0],
            ]
        )
        lb = np.concatenate(
            [
                np.full(9, -3072.0),
                [-256.0, -256.0, -256.0, -256.0, 0.0, 0.0, 0.0, 0.0],
                np.full(17, -10.0),
                [0.0, 0.75],
            ]
        )
        ub = np.concatenate(
            [
                np.full(9, 3072.0),
                [255.0, 255.0, 255.0, 255.0, 255.0, 255.0, 255.0, 255.0],
                np.full(17, 10.0),
                [0.25, 1.0],
            ]
        )

        def unpack(p):
            return p[:9], p[9:17], _softmax_gamma96(p[17:34], p[34], p[35])

    sqrt_w = np.sqrt(train_w)

    def residuals(p):
        mat, coef, g96 = unpack(p)
        pred = forward_bionz_x(train_rgb, mat, coef, g96, fixed_deltas)
        de = ciede2000(srgb_to_lab(pred), train_lab)
        # Gentle regularization keeping matrix/coef physically tame
        reg = np.array([0.0005 * np.linalg.norm(mat - np.eye(3).ravel() * 1024.0) / 1024.0])
        return np.concatenate([sqrt_w * de, reg])

    res = least_squares(residuals, x0, bounds=(lb, ub), loss="soft_l1", f_scale=2.0, max_nfev=max_nfev)
    mat, coef, g96 = unpack(res.x)
    mat_q = np.clip(np.rint(mat), -4096, 4096).astype(np.int32)
    coef_q = np.rint(coef).astype(np.int32)
    coef_q[:4] = np.clip(coef_q[:4], -256, 255)
    coef_q[4:] = np.clip(coef_q[4:], 0, 255)
    g96_q = np.array(_quantize_gamma96(g96), dtype=np.int32)
    return mat_q, coef_q, g96_q


def fit_target_look(
    target_eval_srgb,
    look_id: str,
    name: str,
    n_train: int = 1000,
    n_val: int = 600,
    joint_polish: bool = True,
    max_nfev: int = 100,
) -> FitResult:
    """Fit any sRGB->sRGB color transform into a quantized ILCE-7C BIONZ X 4-stage LookSlot."""
    train_rgb, train_w, val_rgb = make_cohorts(n_train=n_train, n_val=n_val)
    train_tgt = np.clip(target_eval_srgb(train_rgb), 0.0, 1.0)
    val_tgt = np.clip(target_eval_srgb(val_rgb), 0.0, 1.0)
    train_lab = srgb_to_lab(train_tgt)
    val_lab = srgb_to_lab(val_tgt)

    # Detect pure monochrome targets automatically (zero chroma output)
    max_chroma_diff = float(np.max(np.abs(val_tgt[:, 0] - val_tgt[:, 1])) + np.max(np.abs(val_tgt[:, 1] - val_tgt[:, 2])))
    monochrome = max_chroma_diff < 0.015

    # Baseline error (stock ST unchanged)
    base_tr = float(np.mean(ciede2000(srgb_to_lab(train_rgb), train_lab)))
    base_va = float(np.mean(ciede2000(srgb_to_lab(val_rgb), val_lab)))

    # Stage 1-3 joint perceptual fit
    mat_q, coef_q, g96_q = _fit_native_3stage(train_rgb, train_lab, train_w, monochrome=monochrome, max_nfev=max_nfev)
    pred3_tr = forward_bionz_x(train_rgb, mat_q, coef_q, g96_q, None)
    pred3_va = forward_bionz_x(val_rgb, mat_q, coef_q, g96_q, None)
    de3_tr = ciede2000(srgb_to_lab(pred3_tr), train_lab)
    de3_va = ciede2000(srgb_to_lab(pred3_va), val_lab)

    # Stage 4: FISTA 5x9x9 Laplacian grid fit (select best smoothness lambda on validation ΔE00)
    # Pure monochrome locks grid_enabled=False (hardware zero-chroma guarantee, zero shadow color noise!)
    if monochrome:
        best_deltas = np.zeros((405, 3), dtype=np.int32)
        grid_enabled = False
    else:
        best_deltas = np.zeros((405, 3), dtype=np.int32)
        best_score = float(np.mean(de3_va) + 0.12 * np.percentile(de3_va, 95))
        for lam in (0.04, 0.10, 0.22):
            cand = _fit_grid_fista(pred3_tr, train_tgt, train_w, smooth_lambda=lam)
            pred4 = apply_grid405(pred3_va, cand)
            de4 = ciede2000(srgb_to_lab(pred4), val_lab)
            score = float(np.mean(de4) + 0.12 * np.percentile(de4, 95))
            if score < best_score:
                best_score = score
                best_deltas = cand
        grid_enabled = bool(np.any(best_deltas != 0))

        # Optional 1-round alternating joint polish
        if joint_polish and grid_enabled:
            mat2, coef2, g96_2 = _fit_native_3stage(
                train_rgb, train_lab, train_w, monochrome=False, fixed_deltas=best_deltas, max_nfev=max(40, max_nfev // 2)
            )
            p3_tr2 = forward_bionz_x(train_rgb, mat2, coef2, g96_2, None)
            p3_va2 = forward_bionz_x(val_rgb, mat2, coef2, g96_2, None)
            d2 = _fit_grid_fista(p3_tr2, train_tgt, train_w, smooth_lambda=0.08)
            de4_2 = ciede2000(srgb_to_lab(apply_grid405(p3_va2, d2)), val_lab)
            score2 = float(np.mean(de4_2) + 0.12 * np.percentile(de4_2, 95))
            if score2 < best_score:
                mat_q, coef_q, g96_q, best_deltas = mat2, coef2, g96_2, d2

    pred4_tr = forward_bionz_x(train_rgb, mat_q, coef_q, g96_q, best_deltas if grid_enabled else None)
    pred4_va = forward_bionz_x(val_rgb, mat_q, coef_q, g96_q, best_deltas if grid_enabled else None)
    de4_tr = ciede2000(srgb_to_lab(pred4_tr), train_lab)
    de4_va = ciede2000(srgb_to_lab(pred4_va), val_lab)

    slot = LookSlot(
        look_id=look_id,
        name=name,
        matrix9=[int(x) for x in mat_q.tolist()],
        coef8=[int(x) for x in coef_q.tolist()],
        gamma96=[int(x) for x in g96_q.tolist()],
        grid405_phys=pack_grid_logical(best_deltas) if grid_enabled else [0] * 405,
        grid_enabled=grid_enabled,
    )
    return FitResult(
        slot=slot,
        deltas_logical=best_deltas,
        train_metrics=FitMetrics(
            baseline_mean_de00=base_tr,
            stage3_mean_de00=float(np.mean(de3_tr)),
            stage3_p95_de00=float(np.percentile(de3_tr, 95)),
            stage4_mean_de00=float(np.mean(de4_tr)),
            stage4_p95_de00=float(np.percentile(de4_tr, 95)),
            stage4_max_de00=float(np.max(de4_tr)),
            monochrome=monochrome,
        ),
        val_metrics=FitMetrics(
            baseline_mean_de00=base_va,
            stage3_mean_de00=float(np.mean(de3_va)),
            stage3_p95_de00=float(np.percentile(de3_va, 95)),
            stage4_mean_de00=float(np.mean(de4_va)),
            stage4_p95_de00=float(np.percentile(de4_va, 95)),
            stage4_max_de00=float(np.max(de4_va)),
            monochrome=monochrome,
        ),
    )
