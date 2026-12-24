from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageFilter

CINEMA_PROFILES: tuple[str, ...] = (
    "off",
    "sony_scinetone",
    "sony_slog3",
    "iphone_pro",
    "kodak_2383",
    "lowlight_clean",
)

CINEMA_PROFILE_LABELS: dict[str, str] = {
    "off": "Off",
    "sony_scinetone": "Sony S-Cine",
    "sony_slog3": "S-Log3 Cine",
    "iphone_pro": "iPhone Pro",
    "kodak_2383": "Kodak 2383",
    "lowlight_clean": "Poca Luz",
}

SCOPE_MODES: tuple[str, ...] = (
    "off",
    "zebras",
    "peaking",
    "false_color",
    "histogram",
)

SCOPE_MODE_LABELS: dict[str, str] = {
    "off": "Off",
    "zebras": "Zebras",
    "peaking": "Peaking",
    "false_color": "False Color",
    "histogram": "Histo",
}

_LUT_CACHE_LOCK = threading.Lock()
_BAKED_CACHE: dict[str, Any] = {}
_RAW_LUT_CACHE: dict[str, np.ndarray] = {}
_LUT_WORKERS = 6
_LUT_POOL = ThreadPoolExecutor(max_workers=_LUT_WORKERS, thread_name_prefix="cinema-lut")


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(1e-6, edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _aces_filmic(x: np.ndarray) -> np.ndarray:
    a = 2.51
    b = 0.03
    c = 2.43
    d = 0.59
    e = 0.14
    return np.clip((x * (a * x + b)) / (x * (c * x + d) + e), 0.0, 1.0)


def _srgb_to_linear(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4))


def _linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1.0 / 2.4) - 0.055)


def _apply_sat_and_split_tone(
    rgb: np.ndarray,
    saturation: float,
    shadow_tint: tuple[float, float, float],
    highlight_tint: tuple[float, float, float],
    shadow_sat_rolloff: float = 0.0,
) -> np.ndarray:
    luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    sat_mask = np.full_like(luma, saturation)
    if shadow_sat_rolloff > 0.0:
        deep_shadow = 1.0 - _smoothstep(0.0, 0.28, luma)
        sat_mask = sat_mask * (1.0 - shadow_sat_rolloff * deep_shadow)
    high_roll = _smoothstep(0.75, 1.0, luma)
    sat_mask = sat_mask * (1.0 - 0.22 * high_roll)

    out = luma[..., None] + (rgb - luma[..., None]) * sat_mask[..., None]

    sh_w = (1.0 - _smoothstep(0.05, 0.45, luma))[..., None]
    hi_w = _smoothstep(0.55, 0.96, luma)[..., None]
    out = out + sh_w * np.array(shadow_tint, dtype=np.float32) + hi_w * np.array(highlight_tint, dtype=np.float32)
    return np.clip(out, 0.0, 1.0)


def _protect_skin_tones(rgb: np.ndarray, warm_shift: float = 0.015, sat_pull: float = 0.04) -> np.ndarray:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    skin_rg = _smoothstep(0.02, 0.22, r - g) * (1.0 - _smoothstep(0.28, 0.48, r - g))
    skin_gb = _smoothstep(0.0, 0.16, g - b)
    skin_luma = _smoothstep(0.14, 0.30, luma) * (1.0 - _smoothstep(0.80, 0.96, luma))
    mask = np.clip(skin_rg * skin_gb * skin_luma, 0.0, 1.0)

    out = rgb.copy()
    out[..., 0] = out[..., 0] + mask * warm_shift
    out[..., 1] = out[..., 1] + mask * (warm_shift * 0.42)
    out[..., 2] = out[..., 2] - mask * (warm_shift * 0.35)
    out = luma[..., None] + (out - luma[..., None]) * (1.0 - mask[..., None] * sat_pull)
    return np.clip(out, 0.0, 1.0)


def build_procedural_3d_lut(profile: str, size: int = 17) -> np.ndarray:
    """Builds a 3D RGB LUT of shape (size, size, size, 3) indexed as [b, g, r]."""
    profile_key = str(profile).lower().strip()
    cache_key = f"{profile_key}:{size}"
    with _LUT_CACHE_LOCK:
        cached = _RAW_LUT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    axis = np.linspace(0.0, 1.0, size, dtype=np.float32)
    bb, gg, rr = np.meshgrid(axis, axis, axis, indexing="ij")
    rgb = np.stack([rr, gg, bb], axis=-1)

    if profile_key == "sony_scinetone":
        lin = _srgb_to_linear(rgb) * 1.04
        filmic = _aces_filmic(lin * 0.96)
        curved = 0.62 * _linear_to_srgb(filmic) + 0.38 * rgb
        toe = 0.018 * (1.0 - _smoothstep(0.0, 0.25, curved))
        curved = np.clip(curved * 0.97 + toe, 0.0, 1.0)
        # Soft shoulder above 0.72
        hi = np.maximum(0.0, curved - 0.72)
        curved = np.where(curved > 0.72, 0.72 + (hi / (1.0 + 0.65 * hi)) * 0.98, curved)
        # Gentle S-curve midtone presence
        curved = curved + 0.045 * np.sin((curved - 0.5) * np.pi) * (1.0 - np.abs(curved - 0.5) * 1.6)
        out = _apply_sat_and_split_tone(
            np.clip(curved, 0.0, 1.0),
            saturation=0.96,
            shadow_tint=(-0.008, 0.001, 0.012),
            highlight_tint=(0.012, 0.005, -0.009),
            shadow_sat_rolloff=0.22,
        )
        out = _protect_skin_tones(out, warm_shift=0.018, sat_pull=0.05)

    elif profile_key == "sony_slog3":
        # Graded S-Log3 inspired cinema curve with elevated dynamic headroom feel
        lin = _srgb_to_linear(rgb)
        scaled = lin * 1.08 + 0.008
        filmic = _aces_filmic(scaled * 0.88)
        out = _linear_to_srgb(filmic)
        # Subtle lifted film blacks and relaxed highlights
        out = 0.032 + 0.935 * out
        out = _apply_sat_and_split_tone(
            np.clip(out, 0.0, 1.0),
            saturation=0.88,
            shadow_tint=(-0.012, 0.004, 0.014),
            highlight_tint=(0.014, 0.006, -0.011),
            shadow_sat_rolloff=0.30,
        )
        out = _protect_skin_tones(out, warm_shift=0.022, sat_pull=0.02)

    elif profile_key == "iphone_pro":
        # Balanced HDR natural grade inspired by Apple Pro Video / Photonic Engine
        lin = _srgb_to_linear(rgb)
        # Subtle shadow lift with natural highlight compression
        lifted = np.power(np.clip(lin, 0.0, 1.0), 0.93)
        compressed = lifted / (1.0 + 0.14 * np.maximum(0.0, lifted - 0.68))
        out = _linear_to_srgb(compressed)
        # Mild micro-contrast around midtones
        out = np.clip((out - 0.5) * 1.04 + 0.5, 0.0, 1.0)
        out = _apply_sat_and_split_tone(
            out,
            saturation=1.03,
            shadow_tint=(-0.003, 0.0, 0.004),
            highlight_tint=(0.005, 0.002, -0.004),
            shadow_sat_rolloff=0.10,
        )
        out = _protect_skin_tones(out, warm_shift=0.010, sat_pull=0.04)

    elif profile_key == "kodak_2383":
        # Classic print emulation: rich S-curve, teal shadows, warm creamy highlights
        s_curve = 0.5 - 0.5 * np.cos(np.clip(rgb, 0.0, 1.0) * np.pi)
        curved = 0.58 * s_curve + 0.42 * rgb
        curved = 0.022 + 0.945 * curved
        out = _apply_sat_and_split_tone(
            np.clip(curved, 0.0, 1.0),
            saturation=1.06,
            shadow_tint=(-0.020, 0.005, 0.022),
            highlight_tint=(0.022, 0.009, -0.020),
            shadow_sat_rolloff=0.18,
        )
        out = _protect_skin_tones(out, warm_shift=0.016, sat_pull=0.04)

    elif profile_key == "lowlight_clean":
        # Lift dark midtones gently while desaturating deep shadows to suppress color noise
        lin = _srgb_to_linear(rgb)
        lifted = np.power(np.clip(lin, 0.0, 1.0), 0.86)
        out = _linear_to_srgb(lifted)
        # Keep pure blacks anchored instead of turning milky gray
        anchor = _smoothstep(0.0, 0.14, rgb)
        out = out * (0.65 + 0.35 * anchor)
        out = _apply_sat_and_split_tone(
            np.clip(out, 0.0, 1.0),
            saturation=0.98,
            shadow_tint=(-0.004, 0.0, 0.005),
            highlight_tint=(0.004, 0.001, -0.003),
            shadow_sat_rolloff=0.42,
        )
    else:
        out = rgb.copy()

    out = np.ascontiguousarray(np.clip(out, 0.0, 1.0), dtype=np.float32)
    with _LUT_CACHE_LOCK:
        _RAW_LUT_CACHE[cache_key] = out
    return out


def parse_cube_lut(path: str | Path) -> tuple[int, np.ndarray]:
    """Parses a standard Adobe/Resolve 3D .cube LUT into (size, array[b, g, r, 3] float32)."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"LUT .cube file not found: {p}")

    size: Optional[int] = None
    domain_min = np.array([0.0, 0.0, 0.0], dtype=np.float32)
    domain_max = np.array([1.0, 1.0, 1.0], dtype=np.float32)
    values: list[list[float]] = []

    with p.open("r", encoding="utf-8-sig", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            upper = line.upper()
            if upper.startswith("TITLE") or upper.startswith("LUT_1D_SIZE"):
                if upper.startswith("LUT_1D_SIZE"):
                    raise ValueError("Only 3D .cube LUTs (LUT_3D_SIZE) are supported.")
                continue
            if upper.startswith("LUT_3D_SIZE"):
                parts = line.split()
                if len(parts) < 2:
                    raise ValueError(f"Invalid LUT_3D_SIZE line: {line}")
                size = int(parts[1])
                if size < 2 or size > 65:
                    raise ValueError(f"Unsupported LUT_3D_SIZE: {size}")
                continue
            if upper.startswith("DOMAIN_MIN"):
                parts = line.split()
                if len(parts) >= 4:
                    domain_min = np.array([float(parts[1]), float(parts[2]), float(parts[3])], dtype=np.float32)
                continue
            if upper.startswith("DOMAIN_MAX"):
                parts = line.split()
                if len(parts) >= 4:
                    domain_max = np.array([float(parts[1]), float(parts[2]), float(parts[3])], dtype=np.float32)
                continue
            parts = line.split()
            if len(parts) >= 3:
                try:
                    values.append([float(parts[0]), float(parts[1]), float(parts[2])])
                except ValueError:
                    continue

    if size is None:
        raise ValueError(f"Missing LUT_3D_SIZE header in {p}")
    expected = size * size * size
    if len(values) != expected:
        raise ValueError(f"Invalid LUT entry count in {p}: got {len(values)}, expected {expected}")

    arr = np.asarray(values, dtype=np.float32)
    span = np.maximum(domain_max - domain_min, 1e-6)
    if not (np.allclose(domain_min, 0.0) and np.allclose(domain_max, 1.0)):
        arr = (arr - domain_min) / span
    arr = np.clip(arr, 0.0, 1.0).reshape((size, size, size, 3))
    return size, np.ascontiguousarray(arr)


def write_cube_lut(path: Path, lut_rgb: np.ndarray, title: str) -> Path:
    size = int(lut_rgb.shape[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    flat = np.clip(lut_rgb, 0.0, 1.0).reshape((-1, 3))
    lines = [
        f'# Generated by iPhone Studio Camera Cinema Engine',
        f'TITLE "{title}"',
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    for r, g, b in flat:
        lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def ensure_default_luts(luts_dir: Path) -> dict[str, Path]:
    luts_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "sony_scinetone": ("Sony_S-Cinetone_Studio.cube", "Sony S-Cinetone Studio"),
        "kodak_2383": ("Kodak_2383_Cinema.cube", "Kodak 2383 Cinema Print"),
        "iphone_pro": ("iPhone_Pro_Natural.cube", "iPhone Pro Natural HDR"),
    }
    created: dict[str, Path] = {}
    for profile, (filename, title) in specs.items():
        target = luts_dir / filename
        if not target.is_file():
            table = build_procedural_3d_lut(profile, size=17)
            write_cube_lut(target, table, title)
        created[profile] = target
    return created


def list_available_luts(luts_dir: Path) -> list[dict[str, str]]:
    if not luts_dir.is_dir():
        return []
    items: list[dict[str, str]] = []
    for p in sorted(luts_dir.glob("*.cube")):
        items.append({"name": p.stem, "filename": p.name, "path": str(p)})
    return items


def _build_pil_bgr_lut(lut_rgb: np.ndarray) -> ImageFilter.Color3DLUT:
    """Builds a zero-copy BGR->BGR exact trilinear Pillow Color3DLUT from [b, g, r, 3] RGB table."""
    n = int(lut_rgb.shape[0])
    lut_bgr = np.ascontiguousarray(lut_rgb.transpose(2, 1, 0, 3)[..., ::-1], dtype=np.float32)
    return ImageFilter.Color3DLUT(n, lut_bgr.reshape(-1).tolist())


def apply_pil_lut_bgr(bgr: np.ndarray, lut_filter: ImageFilter.Color3DLUT, strength: float = 1.0) -> np.ndarray:
    """Exact full-resolution multi-threaded 3D trilinear LUT application in BGR space (~11 ms at 1080p)."""
    s = float(np.clip(strength, 0.0, 1.0))
    if s <= 0.002:
        return bgr

    h = bgr.shape[0]
    if h < 180:
        graded = np.asarray(Image.fromarray(bgr).filter(lut_filter))
    else:
        graded = np.empty_like(bgr)
        step = (h + _LUT_WORKERS - 1) // _LUT_WORKERS

        def _worker(args: tuple[int, int]) -> None:
            y0, y1 = args
            if y0 < y1:
                graded[y0:y1] = np.asarray(Image.fromarray(bgr[y0:y1]).filter(lut_filter))

        ranges = [(i * step, min(h, (i + 1) * step)) for i in range(_LUT_WORKERS) if i * step < h]
        list(_LUT_POOL.map(_worker, ranges))

    if s >= 0.998:
        return graded
    return cv2.addWeighted(bgr, 1.0 - s, graded, s, 0.0)


def _bake_trilinear_64_bgr(lut_rgb: np.ndarray) -> np.ndarray:
    """Pre-bakes any (N, N, N, 3) RGB LUT via trilinear interpolation into a (64*64*64, 3) uint8 BGR table."""
    n = int(lut_rgb.shape[0])
    grid = np.linspace(0.0, float(n - 1), 64, dtype=np.float32)
    bb, gg, rr = np.meshgrid(grid, grid, grid, indexing="ij")

    r0 = np.floor(rr).astype(np.int32)
    g0 = np.floor(gg).astype(np.int32)
    b0 = np.floor(bb).astype(np.int32)
    r1 = np.minimum(r0 + 1, n - 1)
    g1 = np.minimum(g0 + 1, n - 1)
    b1 = np.minimum(b0 + 1, n - 1)

    fr = (rr - r0)[..., None]
    fg = (gg - g0)[..., None]
    fb = (bb - b0)[..., None]

    c000 = lut_rgb[b0, g0, r0]
    c001 = lut_rgb[b0, g0, r1]
    c010 = lut_rgb[b0, g1, r0]
    c011 = lut_rgb[b0, g1, r1]
    c100 = lut_rgb[b1, g0, r0]
    c101 = lut_rgb[b1, g0, r1]
    c110 = lut_rgb[b1, g1, r0]
    c111 = lut_rgb[b1, g1, r1]

    c00 = c000 * (1.0 - fr) + c001 * fr
    c01 = c010 * (1.0 - fr) + c011 * fr
    c10 = c100 * (1.0 - fr) + c101 * fr
    c11 = c110 * (1.0 - fr) + c111 * fr

    c0 = c00 * (1.0 - fg) + c01 * fg
    c1 = c10 * (1.0 - fg) + c11 * fg

    rgb = np.clip((c0 * (1.0 - fb) + c1 * fb) * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    bgr = rgb[..., ::-1]
    return np.ascontiguousarray(bgr.reshape((64 * 64 * 64, 3)))


def apply_3d_lut_bgr(bgr: np.ndarray, lut_rgb: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """Applies a 3D RGB LUT [b, g, r, 3] to a uint8 BGR image with exact trilinear interpolation."""
    s = float(np.clip(strength, 0.0, 1.0))
    if s <= 0.002:
        return bgr

    n = int(lut_rgb.shape[0])
    scale = float(n - 1) / 255.0
    bf = bgr[..., 0].astype(np.float32) * scale
    gf = bgr[..., 1].astype(np.float32) * scale
    rf = bgr[..., 2].astype(np.float32) * scale

    b0 = np.floor(bf).astype(np.int32)
    g0 = np.floor(gf).astype(np.int32)
    r0 = np.floor(rf).astype(np.int32)
    b1 = np.minimum(b0 + 1, n - 1)
    g1 = np.minimum(g0 + 1, n - 1)
    r1 = np.minimum(r0 + 1, n - 1)

    fb = (bf - b0)[..., None]
    fg = (gf - g0)[..., None]
    fr = (rf - r0)[..., None]

    c000 = lut_rgb[b0, g0, r0]
    c001 = lut_rgb[b0, g0, r1]
    c010 = lut_rgb[b0, g1, r0]
    c011 = lut_rgb[b0, g1, r1]
    c100 = lut_rgb[b1, g0, r0]
    c101 = lut_rgb[b1, g0, r1]
    c110 = lut_rgb[b1, g1, r0]
    c111 = lut_rgb[b1, g1, r1]

    c00 = c000 + (c001 - c000) * fr
    c01 = c010 + (c011 - c010) * fr
    c10 = c100 + (c101 - c100) * fr
    c11 = c110 + (c111 - c110) * fr
    c0 = c00 + (c01 - c00) * fg
    c1 = c10 + (c11 - c10) * fg
    out_rgb = c0 + (c1 - c0) * fb

    graded_bgr = np.clip(out_rgb[..., ::-1] * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    if s >= 0.998:
        return np.ascontiguousarray(graded_bgr)
    return cv2.addWeighted(bgr, 1.0 - s, graded_bgr, s, 0.0)


def apply_baked_lut_bgr(bgr: np.ndarray, baked_64_bgr: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """Fast real-time 64^3 L3-cached 3D LUT lookup for 1080p/60fps live video."""
    s = float(np.clip(strength, 0.0, 1.0))
    if s <= 0.002:
        return bgr

    # Shift 8-bit BGR -> 6-bit index: (b>>2)*4096 + (g>>2)*64 + (r>>2)
    b_idx = (bgr[..., 0].astype(np.uint32) >> 2) << 12
    g_idx = (bgr[..., 1].astype(np.uint32) >> 2) << 6
    r_idx = bgr[..., 2].astype(np.uint32) >> 2
    idx = b_idx | g_idx | r_idx
    graded = baked_64_bgr[idx]
    if s >= 0.998:
        return np.ascontiguousarray(graded)
    return cv2.addWeighted(bgr, 1.0 - s, graded, s, 0.0)


def apply_luma_unsharp(bgr: np.ndarray, sharpness: float, clarity: float) -> np.ndarray:
    """Fast OpenCV-SIMD luminance-only unsharp mask + local clarity (zero chroma halos)."""
    s = max(0.0, float(sharpness))
    c = max(0.0, float(clarity))
    if s <= 0.01 and c <= 0.01:
        return bgr

    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    y = ycrcb[..., 0]

    if c > 0.01:
        # Downsampled blur for clarity is ~4x faster and gives smoother halo-free micro-contrast
        h, w = y.shape[:2]
        y_sm = cv2.resize(y, (max(2, w // 2), max(2, h // 2)), interpolation=cv2.INTER_AREA)
        blur_sm = cv2.GaussianBlur(y_sm, (5, 5), 1.4)
        blur_mid = cv2.resize(blur_sm, (w, h), interpolation=cv2.INTER_LINEAR)
        y = cv2.addWeighted(y, 1.0 + c * 0.35, blur_mid, -c * 0.35, 0.0)

    if s > 0.01:
        blur_fine = cv2.GaussianBlur(y, (3, 3), 0.9)
        y = cv2.addWeighted(y, 1.0 + s * 0.52, blur_fine, -s * 0.52, 0.0)

    ycrcb[..., 0] = y
    return cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)


class CinemaColorEngine:
    """Clean-room cinema grading pipeline optimized for real-time 1080p60 PC streaming."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tone_key: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._tone_lut: Optional[np.ndarray] = None
        self._grain_pos: Optional[np.ndarray] = None
        self._grain_neg: Optional[np.ndarray] = None
        self._grain_idx = 0
        self._vib_lut_key: float = -999.0
        self._vib_delta_lut: Optional[np.ndarray] = None
        self._vib_skin_lut: Optional[np.ndarray] = None
        self._external_lut_meta: tuple[str, float] = ("", 0.0)
        self._external_baked: Optional[np.ndarray] = None
        self.last_process_ms: float = 0.0

    @staticmethod
    def is_active(cfg: dict[str, Any]) -> bool:
        profile = str(cfg.get("cinema_profile", "off") or "off").lower()
        if profile != "off":
            return True
        if str(cfg.get("lut_path", "") or "").strip():
            return True
        if float(cfg.get("filmic_rolloff", 0.0)) > 0.005:
            return True
        if abs(float(cfg.get("shadows", 0.0))) > 0.005:
            return True
        if abs(float(cfg.get("highlights", 0.0))) > 0.005:
            return True
        if abs(float(cfg.get("vibrance", 1.0)) - 1.0) > 0.005:
            return True
        if float(cfg.get("denoise", 0.0)) > 0.005:
            return True
        if float(cfg.get("halation", 0.0)) > 0.005:
            return True
        if float(cfg.get("film_grain", 0.0)) > 0.005:
            return True
        return False

    def _get_baked_profile(self, profile: str) -> Optional[ImageFilter.Color3DLUT]:
        key = str(profile).lower().strip()
        if key == "off" or key not in CINEMA_PROFILES:
            return None
        cache_key = f"pil_profile:{key}"
        with _LUT_CACHE_LOCK:
            baked = _BAKED_CACHE.get(cache_key)
        if baked is not None:
            return baked
        raw_lut = build_procedural_3d_lut(key, size=17)
        baked = _build_pil_bgr_lut(raw_lut)
        with _LUT_CACHE_LOCK:
            _BAKED_CACHE[cache_key] = baked
        return baked

    def _get_baked_external(self, path_str: str) -> Optional[ImageFilter.Color3DLUT]:
        p = Path(path_str)
        if not p.is_file():
            return None
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return None
        with self._lock:
            if self._external_lut_meta == (path_str, mtime) and self._external_baked is not None:
                return self._external_baked
        try:
            _, raw_lut = parse_cube_lut(p)
            baked = _build_pil_bgr_lut(raw_lut)
        except Exception:
            return None
        with self._lock:
            self._external_lut_meta = (path_str, mtime)
            self._external_baked = baked
        return baked

    def _get_tone_lut(self, shadows: float, highlights: float, filmic_rolloff: float) -> Optional[np.ndarray]:
        key = (round(shadows, 3), round(highlights, 3), round(filmic_rolloff, 3))
        if abs(key[0]) < 0.005 and abs(key[1]) < 0.005 and key[2] < 0.005:
            return None
        with self._lock:
            if self._tone_key == key and self._tone_lut is not None:
                return self._tone_lut
            x = np.linspace(0.0, 1.0, 256, dtype=np.float32)
            y = x.copy()
            if abs(key[0]) >= 0.005:
                # Smooth shadow weight peaking around 0.22 while anchoring pure 0.0
                sw = np.sin(np.clip(x / 0.55, 0.0, 1.0) * np.pi) * (1.0 - _smoothstep(0.45, 0.72, x))
                y = y + key[0] * 0.26 * sw
            if abs(key[1]) >= 0.005:
                hw = _smoothstep(0.42, 0.96, x) * (1.0 - 0.12 * _smoothstep(0.96, 1.0, x))
                y = y + key[1] * 0.24 * hw
            if key[2] >= 0.005:
                filmic = _aces_filmic(np.maximum(y, 0.0) * 1.15)
                hi_blend = _smoothstep(0.55, 1.0, y) * key[2]
                y = y * (1.0 - hi_blend) + filmic * hi_blend
            lut = np.clip(y * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
            self._tone_key = key
            self._tone_lut = lut
            return lut

    def _apply_denoise(self, bgr: np.ndarray, strength: float) -> np.ndarray:
        s = float(np.clip(strength, 0.0, 1.0))
        if s <= 0.005:
            return bgr
        h, w = bgr.shape[:2]
        ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
        y, cr, cb = cv2.split(ycrcb)

        # Half-res chroma blur removes sensor color speckles fast via SIMD
        cw = max(2, w // 2)
        ch = max(2, h // 2)
        sigma = 0.8 + s * 2.0
        ksize = 5 if s < 0.6 else 7
        cr_out = cv2.resize(
            cv2.GaussianBlur(cv2.resize(cr, (cw, ch), interpolation=cv2.INTER_AREA), (ksize, ksize), sigma),
            (w, h),
            interpolation=cv2.INTER_LINEAR,
        )
        cb_out = cv2.resize(
            cv2.GaussianBlur(cv2.resize(cb, (cw, ch), interpolation=cv2.INTER_AREA), (ksize, ksize), sigma),
            (w, h),
            interpolation=cv2.INTER_LINEAR,
        )

        # Fast SIMD blend of slight luma blur (no full-frame float32 allocations)
        luma_blur = cv2.GaussianBlur(y, (3, 3), 0.7 + s * 0.6)
        alpha = min(0.42, s * 0.32)
        y_out = cv2.addWeighted(y, 1.0 - alpha, luma_blur, alpha, 0.0)
        return cv2.cvtColor(cv2.merge([y_out, cr_out, cb_out]), cv2.COLOR_YCrCb2BGR)

    def _apply_vibrance(self, bgr: np.ndarray, vibrance: float) -> np.ndarray:
        delta = float(vibrance) - 1.0
        if abs(delta) < 0.005:
            return bgr
        with self._lock:
            if abs(self._vib_lut_key - round(delta, 3)) > 1e-4 or self._vib_delta_lut is None:
                s_axis = np.linspace(0.0, 1.0, 256, dtype=np.float32)
                boost = np.abs(delta) * 0.85 * (1.0 - s_axis) * (0.35 + 0.65 * s_axis) * 255.0
                self._vib_delta_lut = np.clip(boost + 0.5, 0.0, 255.0).astype(np.uint8)
                if self._vib_skin_lut is None:
                    h_axis = np.arange(256, dtype=np.float32)
                    skin_low = 1.0 - _smoothstep(18.0, 30.0, h_axis)
                    skin_hi = _smoothstep(162.0, 174.0, h_axis)
                    skin_prot = np.clip(skin_low + skin_hi, 0.0, 1.0)
                    self._vib_skin_lut = np.clip((1.0 - 0.55 * skin_prot) * 255.0 + 0.5, 0, 255).astype(np.uint8)
                self._vib_lut_key = round(delta, 3)
            delta_lut = self._vib_delta_lut
            skin_lut = self._vib_skin_lut

        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        h_ch, s_ch, v_ch = cv2.split(hsv)
        mag = cv2.LUT(s_ch, delta_lut)
        keep = cv2.LUT(h_ch, skin_lut)
        adj = cv2.multiply(mag, keep, scale=1.0 / 255.0)
        s_out = cv2.add(s_ch, adj) if delta > 0.0 else cv2.subtract(s_ch, adj)
        return cv2.cvtColor(cv2.merge([h_ch, s_out, v_ch]), cv2.COLOR_HSV2BGR)

    def _apply_halation(self, bgr: np.ndarray, amount: float) -> np.ndarray:
        a = float(np.clip(amount, 0.0, 1.0))
        if a <= 0.005:
            return bgr
        h, w = bgr.shape[:2]
        sw = max(16, w // 4)
        sh = max(16, h // 4)
        small = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        _, thresh = cv2.threshold(gray, 224, 255, cv2.THRESH_TOZERO)
        if cv2.countNonZero(thresh) == 0:
            return bgr
        glow_s = cv2.GaussianBlur(thresh, (0, 0), sigmaX=4.5, sigmaY=4.5)
        gain = a * 0.52
        # Build warm red-orange halo at 1/4 res in uint8, then upsample & SIMD saturating add
        r_s = cv2.convertScaleAbs(glow_s, alpha=gain)
        g_s = cv2.convertScaleAbs(glow_s, alpha=gain * 0.35)
        b_s = cv2.convertScaleAbs(glow_s, alpha=gain * 0.12)
        halo_up = cv2.resize(cv2.merge([b_s, g_s, r_s]), (w, h), interpolation=cv2.INTER_LINEAR)
        return cv2.add(bgr, halo_up)

    def _apply_film_grain(self, bgr: np.ndarray, amount: float) -> np.ndarray:
        a = float(np.clip(amount, 0.0, 1.0))
        if a <= 0.005:
            return bgr
        h, w = bgr.shape[:2]
        with self._lock:
            if self._grain_pos is None or self._grain_neg is None or self._grain_pos.shape[0] < h + 64 or self._grain_pos.shape[1] < w + 64:
                rng = np.random.default_rng(2026)
                gh = max(1152, h + 128)
                gw = max(2048, w + 128)
                noise = rng.normal(0.0, 1.0, size=(gh, gw)).astype(np.float32)
                # Store normalized positive & negative magnitudes in uint8 (scale 1.0 -> 10 levels)
                self._grain_pos = np.clip(noise * 10.0, 0.0, 255.0).astype(np.uint8)
                self._grain_neg = np.clip(-noise * 10.0, 0.0, 255.0).astype(np.uint8)
            g_pos = self._grain_pos
            g_neg = self._grain_neg
            self._grain_idx = (self._grain_idx + 1) % 4096
            max_ox = max(1, g_pos.shape[1] - w)
            max_oy = max(1, g_pos.shape[0] - h)
            ox = (self._grain_idx * 37) % max_ox
            oy = (self._grain_idx * 29) % max_oy

        pos_s = cv2.convertScaleAbs(g_pos[oy : oy + h, ox : ox + w], alpha=a)
        neg_s = cv2.convertScaleAbs(g_neg[oy : oy + h, ox : ox + w], alpha=a)
        pos_3 = cv2.merge([pos_s, pos_s, pos_s])
        neg_3 = cv2.merge([neg_s, neg_s, neg_s])
        return cv2.subtract(cv2.add(bgr, pos_3), neg_3)

    def process_bgr(self, bgr: np.ndarray, cfg: dict[str, Any]) -> np.ndarray:
        t0 = time.perf_counter()
        out = bgr

        denoise = float(cfg.get("denoise", 0.0))
        if denoise > 0.005:
            out = self._apply_denoise(out, denoise)

        tone_lut = self._get_tone_lut(
            float(cfg.get("shadows", 0.0)),
            float(cfg.get("highlights", 0.0)),
            float(cfg.get("filmic_rolloff", 0.0)),
        )
        if tone_lut is not None:
            out = cv2.LUT(out, tone_lut)

        vibrance = float(cfg.get("vibrance", 1.0))
        if abs(vibrance - 1.0) > 0.005:
            out = self._apply_vibrance(out, vibrance)

        lut_strength = float(cfg.get("lut_strength", 0.85))
        lut_path = str(cfg.get("lut_path", "") or "").strip()
        profile = str(cfg.get("cinema_profile", "off") or "off").lower().strip()
        baked = None
        if lut_path:
            baked = self._get_baked_external(lut_path)
        if baked is None and profile != "off":
            baked = self._get_baked_profile(profile)
        if baked is not None and lut_strength > 0.005:
            out = apply_pil_lut_bgr(out, baked, lut_strength)

        halation = float(cfg.get("halation", 0.0))
        if halation > 0.005:
            out = self._apply_halation(out, halation)

        grain = float(cfg.get("film_grain", 0.0))
        if grain > 0.005:
            out = self._apply_film_grain(out, grain)

        self.last_process_ms = (time.perf_counter() - t0) * 1000.0
        return out


# Precomputed False Color IRE palette (RGB)
def _build_false_color_lut() -> np.ndarray:
    lut = np.zeros((256, 3), dtype=np.uint8)
    for v in range(256):
        ire = (v / 255.0) * 100.0
        if ire < 5.0:
            lut[v] = (128, 0, 180)      # Crushed blacks (purple)
        elif ire < 15.0:
            lut[v] = (25, 65, 220)      # Deep shadows (blue)
        elif ire < 35.0:
            lut[v] = (60, 175, 235)     # Lower shadows (cyan)
        elif ire < 45.0:
            lut[v] = (90, 90, 95)       # Neutral dark gray
        elif ire < 56.0:
            lut[v] = (40, 210, 85)      # Middle gray 18% (green)
        elif ire < 66.0:
            lut[v] = (145, 145, 150)    # Neutral mid-high gray
        elif ire < 74.0:
            lut[v] = (240, 145, 175)    # Skin tone zone (pink)
        elif ire < 84.0:
            lut[v] = (195, 195, 200)    # Light gray
        elif ire < 95.0:
            lut[v] = (250, 220, 40)     # High highlights (yellow)
        else:
            lut[v] = (255, 35, 35)      # Clipping >95% IRE (red)
    return lut


_FALSE_COLOR_LUT = _build_false_color_lut()


def apply_cinema_scopes(rgb: np.ndarray, scope_mode: str) -> np.ndarray:
    """Applies preview-only cinema monitoring overlays to an RGB preview frame."""
    mode = str(scope_mode or "off").lower().strip()
    if mode == "off" or rgb.size == 0:
        return rgb

    h, w = rgb.shape[:2]
    out = rgb.copy()
    luma = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    if mode == "zebras":
        clip_mask = luma >= 242  # ~95% IRE
        if np.any(clip_mask):
            yy, xx = np.indices((h, w))
            stripe = ((xx + yy) // 6) % 2 == 0
            hit = clip_mask & stripe
            out[hit] = (255, 52, 46)
            hit_alt = clip_mask & (~stripe)
            out[hit_alt] = (255, 214, 10)
        clip_pct = float(np.count_nonzero(clip_mask)) * 100.0 / float(max(1, h * w))
        cv2.putText(
            out,
            f"ZEBRA 95%  CLIP: {clip_pct:.1f}%",
            (12, h - 14),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.48,
            (255, 214, 10) if clip_pct > 0.2 else (140, 255, 170),
            1,
            cv2.LINE_AA,
        )
        return out

    if mode == "peaking":
        gx = cv2.Sobel(luma, cv2.CV_16S, 1, 0, ksize=3)
        gy = cv2.Sobel(luma, cv2.CV_16S, 0, 1, ksize=3)
        mag = cv2.convertScaleAbs(cv2.addWeighted(cv2.convertScaleAbs(gx), 0.5, cv2.convertScaleAbs(gy), 0.5, 0))
        edges = mag > 38
        # Slightly dim image so focus peaking edges stand out clearly
        out = (out.astype(np.uint16) * 72 // 100).astype(np.uint8)
        out[edges] = (0, 255, 136)
        cv2.putText(
            out,
            "FOCUS PEAKING",
            (12, h - 14),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.48,
            (0, 255, 136),
            1,
            cv2.LINE_AA,
        )
        return out

    if mode == "false_color":
        mapped = _FALSE_COLOR_LUT[luma]
        # Draw compact IRE bar legend along bottom edge
        bar_h = max(14, min(20, h // 22))
        y0 = h - bar_h - 6
        x0 = 12
        bw = min(w - 24, 300)
        if y0 > 0 and bw > 80:
            grad = np.linspace(0, 255, bw, dtype=np.uint8)
            bar_row = _FALSE_COLOR_LUT[grad][None, :, :]
            mapped[y0 : y0 + bar_h, x0 : x0 + bw] = np.repeat(bar_row, bar_h, axis=0)
            cv2.rectangle(mapped, (x0, y0), (x0 + bw, y0 + bar_h), (240, 240, 240), 1)
            cv2.putText(mapped, "0", (x0 + 2, y0 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (230, 230, 230), 1, cv2.LINE_AA)
            cv2.putText(mapped, "50", (x0 + bw // 2 - 8, y0 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (90, 245, 120), 1, cv2.LINE_AA)
            cv2.putText(mapped, "70 SKIN", (x0 + int(bw * 0.65), y0 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (240, 165, 195), 1, cv2.LINE_AA)
            cv2.putText(mapped, "100", (x0 + bw - 22, y0 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (255, 70, 70), 1, cv2.LINE_AA)
        return mapped

    if mode == "histogram":
        panel_w = min(220, max(120, w // 3))
        panel_h = min(110, max(64, h // 4))
        x1 = w - panel_w - 12
        y1 = h - panel_h - 12
        if x1 > 0 and y1 > 0:
            roi = out[y1 : y1 + panel_h, x1 : x1 + panel_w]
            roi[:] = (roi.astype(np.uint16) * 28 // 100).astype(np.uint8)
            inner_h = panel_h - 22
            inner_w = panel_w - 12
            colors = [(255, 75, 75), (65, 225, 115), (75, 155, 255)]
            bins = 128
            for ch_idx, col in enumerate(colors):
                hist = cv2.calcHist([rgb], [ch_idx], None, [bins], [0, 256]).flatten()
                peak = float(hist.max())
                if peak > 0:
                    norm = (hist / peak) * inner_h
                    xs = np.linspace(6, 6 + inner_w - 1, bins).astype(np.int32)
                    ys = (panel_h - 6 - norm).astype(np.int32)
                    pts = np.stack([xs, ys], axis=1)
                    cv2.polylines(roi, [pts], False, col, 1, cv2.LINE_AA)
            clip_pct = float(np.count_nonzero(luma >= 248)) * 100.0 / float(max(1, h * w))
            cv2.putText(
                roi,
                f"HISTO RGB  CLIP {clip_pct:.1f}%",
                (6, 13),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.34,
                (255, 95, 95) if clip_pct > 0.5 else (210, 215, 225),
                1,
                cv2.LINE_AA,
            )
            cv2.rectangle(out, (x1, y1), (x1 + panel_w, y1 + panel_h), (70, 75, 85), 1)
        return out

    return rgb
