from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from cinema_pipeline import (
    CINEMA_PROFILES,
    SCOPE_MODES,
    CinemaColorEngine,
    apply_luma_unsharp,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config.json"

RESOLUTION_PRESETS: list[dict[str, Any]] = [
    {"id": "4k", "label": "4K Ultra HD", "detail": "3840 x 2160  Nativo Maxima Calidad", "width": 3840, "height": 2160},
    {"id": "1080p", "label": "Full HD", "detail": "1920 x 1080  Nativo Fluido 60fps", "width": 1920, "height": 1080},
    {"id": "2k", "label": "2K QHD", "detail": "2560 x 1440  Virtual OBS", "width": 2560, "height": 1440},
    {"id": "720p", "label": "HD 720p", "detail": "1280 x 720", "width": 1280, "height": 720},
    {"id": "480p", "label": "SD 480p", "detail": "640 x 480", "width": 640, "height": 480},
    {"id": "v1080", "label": "Vertical HD", "detail": "1080 x 1920  Reels", "width": 1080, "height": 1920},
    {"id": "v720", "label": "Vertical 720p", "detail": "720 x 1280  Movil", "width": 720, "height": 1280},
]

LOOK_PRESETS: list[dict[str, Any]] = [
    {
        "id": "natural",
        "label": "Natural",
        "values": {
            "exposure_ev": 0.0,
            "brightness": 0,
            "contrast": 1.0,
            "gain": 1.0,
            "gamma": 1.0,
            "saturation": 1.0,
            "temperature": 0,
            "sharpness": 0.25,
            "clarity": 0.35,
        },
    },
    {
        "id": "cine",
        "label": "Cine",
        "values": {
            "exposure_ev": -0.1,
            "brightness": -4,
            "contrast": 1.18,
            "gain": 1.06,
            "gamma": 0.95,
            "saturation": 0.92,
            "temperature": 6,
            "sharpness": 0.40,
            "clarity": 0.50,
        },
    },
    {
        "id": "vivo",
        "label": "Vivos",
        "values": {
            "exposure_ev": 0.15,
            "brightness": 4,
            "contrast": 1.12,
            "gain": 1.02,
            "gamma": 1.02,
            "saturation": 1.28,
            "temperature": 4,
            "sharpness": 0.45,
            "clarity": 0.55,
        },
    },
    {
        "id": "noche",
        "label": "Luz Baja",
        "values": {
            "exposure_ev": 0.85,
            "brightness": 10,
            "contrast": 1.06,
            "gain": 1.35,
            "gamma": 1.18,
            "saturation": 1.04,
            "temperature": -4,
            "sharpness": 0.20,
            "clarity": 0.25,
        },
    },
    {
        "id": "nitido",
        "label": "Studio",
        "values": {
            "exposure_ev": 0.05,
            "brightness": 2,
            "contrast": 1.10,
            "gain": 1.0,
            "gamma": 1.0,
            "saturation": 1.06,
            "temperature": 2,
            "sharpness": 0.85,
            "clarity": 0.90,
        },
    },
]

DEFAULT_CONFIG: dict[str, Any] = {
    "width": 3840,
    "height": 2160,
    "fps": 30,
    "codec": "hevc",
    "fit_mode": "cover",
    "mirror": False,
    "rotation": 0,
    "blank": False,
    "exposure_ev": 0.0,
    "brightness": 0,
    "contrast": 1.0,
    "gain": 1.0,
    "gamma": 1.0,
    "saturation": 1.0,
    "temperature": 0,
    "sharpness": 0.35,
    "clarity": 0.40,
    "focus_mode": "auto",
    "focus_distance": 0.5,
    "torch": False,
    "hw_zoom": 1.0,
    "hw_iso": -1,
    "hw_wb": -1,
    "hw_lens": 0,
    "tally": False,
    "hwaccel": "auto",
    "faceswap_enabled": False,
    "faceswap_face_path": "",
    "faceswap_similarity": 0.85,
    "faceswap_occlusion_protection": True,
    "faceswap_occluder_path": "",
    "faceswap_preserve_mouth": True,
    "faceswap_mouth_strength": 0.90,
    "faceswap_grain_reinject": 0.65,
    "faceswap_blend_softness": 0.70,
    "faceswap_roi_detect": True,
    "faceswap_det_size": 640,
    "faceswap_roi_size": 320,
    "faceswap_full_every": 60,
    "faceswap_smooth": True,
    "faceswap_smooth_min_cutoff": 1.5,
    "faceswap_smooth_beta": 6.0,
    "faceswap_ttl_frames": 6,
    "faceswap_color_match": True,
    "faceswap_color_strength": 0.90,
    "faceswap_edge_taper": 0.06,
    "faceswap_interp": "linear",
    "faceswap_swapper_path": "",
    "debug_osd": False,
    "ios_lock_on_exit": True,
    "auto_wake_restart": False,
    "cinema_profile": "off",
    "lut_path": "",
    "lut_strength": 0.85,
    "filmic_rolloff": 0.0,
    "shadows": 0.0,
    "highlights": 0.0,
    "vibrance": 1.0,
    "denoise": 0.0,
    "halation": 0.0,
    "film_grain": 0.0,
    "scope_mode": "off",
    "hw_shutter": -1.0,
    "hw_shutter_180": False,
    "hw_ev_bias": 0.0,
    "hw_af_lock": False,
    "rec_codec": "hevc_nvenc",
    "rec_bitrate_mbps": 50,
    "rec_container": "mkv",
}

_CONFIG_LOCK = threading.Lock()

def sanitize_config(raw: dict[str, Any]) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        return cfg

    def _clamp_int(key: str, lo: int, hi: int, even: bool = False) -> None:
        val = raw.get(key)
        if val is not None:
            try:
                num = max(lo, min(hi, int(round(float(val)))))
                if even and (num % 2 != 0):
                    num = max(lo, num - 1)
                cfg[key] = num
            except (TypeError, ValueError):
                pass

    def _clamp_float(key: str, lo: float, hi: float, ndigits: int = 2) -> None:
        val = raw.get(key)
        if val is not None:
            try:
                num = max(lo, min(hi, float(val)))
                cfg[key] = round(num, ndigits)
            except (TypeError, ValueError):
                pass

    _clamp_int("width", 320, 3840, even=True)
    _clamp_int("height", 240, 3840, even=True)
    if raw.get("fps") in (24, 30, 60, "24", "30", "60"):
        cfg["fps"] = int(raw["fps"])
    if raw.get("codec") in ("h264", "hevc"):
        cfg["codec"] = str(raw["codec"])
    if raw.get("fit_mode") in ("cover", "contain"):
        cfg["fit_mode"] = str(raw["fit_mode"])
    if "mirror" in raw:
        cfg["mirror"] = bool(raw["mirror"])
    if raw.get("rotation") in (0, 90, 180, 270, "0", "90", "180", "270"):
        cfg["rotation"] = int(raw["rotation"])
    if "blank" in raw:
        cfg["blank"] = bool(raw["blank"])

    _clamp_float("exposure_ev", -2.0, 2.0, 2)
    _clamp_int("brightness", -50, 50)
    _clamp_float("contrast", 0.5, 2.0, 2)
    _clamp_float("gain", 0.5, 2.0, 2)
    _clamp_float("gamma", 0.5, 2.2, 2)
    _clamp_float("saturation", 0.0, 2.0, 2)
    _clamp_int("temperature", -50, 50)
    _clamp_float("sharpness", 0.0, 2.0, 2)
    _clamp_float("clarity", 0.0, 2.0, 2)

    if raw.get("focus_mode") in ("auto", "manual"):
        cfg["focus_mode"] = str(raw["focus_mode"])
    _clamp_float("focus_distance", 0.0, 1.0, 3)

    if "torch" in raw:
        cfg["torch"] = bool(raw["torch"])
    _clamp_float("hw_zoom", 1.0, 5.0, 2)
    _clamp_int("hw_iso", -1, 6400)
    _clamp_int("hw_wb", -1, 10000)
    _clamp_int("hw_lens", 0, 3)
    if "tally" in raw:
        cfg["tally"] = bool(raw["tally"])
    if "hwaccel" in raw:
        cfg["hwaccel"] = str(raw["hwaccel"])
    if "faceswap_enabled" in raw:
        cfg["faceswap_enabled"] = bool(raw["faceswap_enabled"])
    if "faceswap_face_path" in raw:
        cfg["faceswap_face_path"] = str(raw.get("faceswap_face_path", "") or "")
    _clamp_float("faceswap_similarity", 0.50, 1.00, 2)
    if "faceswap_occlusion_protection" in raw:
        cfg["faceswap_occlusion_protection"] = bool(raw["faceswap_occlusion_protection"])
    if "faceswap_occluder_path" in raw:
        cfg["faceswap_occluder_path"] = str(raw.get("faceswap_occluder_path", "") or "")
    if "faceswap_preserve_mouth" in raw:
        cfg["faceswap_preserve_mouth"] = bool(raw["faceswap_preserve_mouth"])
    _clamp_float("faceswap_mouth_strength", 0.00, 1.00, 2)
    _clamp_float("faceswap_grain_reinject", 0.00, 1.00, 2)
    _clamp_float("faceswap_blend_softness", 0.10, 1.00, 2)
    if "faceswap_roi_detect" in raw:
        cfg["faceswap_roi_detect"] = bool(raw["faceswap_roi_detect"])
    _clamp_int("faceswap_det_size", 160, 1280)
    _clamp_int("faceswap_roi_size", 160, 640)
    _clamp_int("faceswap_full_every", 1, 300)
    if "faceswap_smooth" in raw:
        cfg["faceswap_smooth"] = bool(raw["faceswap_smooth"])
    _clamp_float("faceswap_smooth_min_cutoff", 0.1, 20.0, 2)
    _clamp_float("faceswap_smooth_beta", 0.0, 50.0, 2)
    _clamp_int("faceswap_ttl_frames", 1, 60)
    if "faceswap_color_match" in raw:
        cfg["faceswap_color_match"] = bool(raw["faceswap_color_match"])
    _clamp_float("faceswap_color_strength", 0.00, 1.00, 2)
    _clamp_float("faceswap_edge_taper", 0.00, 0.50, 3)
    if raw.get("faceswap_interp") in ("linear", "cubic"):
        cfg["faceswap_interp"] = str(raw["faceswap_interp"])
    if "faceswap_swapper_path" in raw:
        cfg["faceswap_swapper_path"] = str(raw.get("faceswap_swapper_path", "") or "")
    if "debug_osd" in raw:
        cfg["debug_osd"] = bool(raw["debug_osd"])
    if "ios_lock_on_exit" in raw:
        cfg["ios_lock_on_exit"] = bool(raw["ios_lock_on_exit"])
    if "auto_wake_restart" in raw:
        cfg["auto_wake_restart"] = bool(raw["auto_wake_restart"])
    if "cinema_profile" in raw and str(raw.get("cinema_profile", "off")).lower() in CINEMA_PROFILES:
        cfg["cinema_profile"] = str(raw["cinema_profile"]).lower()
    if "lut_path" in raw:
        cfg["lut_path"] = str(raw.get("lut_path", "") or "")
    _clamp_float("lut_strength", 0.0, 1.0, 2)
    _clamp_float("filmic_rolloff", 0.0, 1.0, 2)
    _clamp_float("shadows", -1.0, 1.0, 2)
    _clamp_float("highlights", -1.0, 1.0, 2)
    _clamp_float("vibrance", 0.0, 2.0, 2)
    _clamp_float("denoise", 0.0, 1.0, 2)
    _clamp_float("halation", 0.0, 1.0, 2)
    _clamp_float("film_grain", 0.0, 1.0, 2)
    if "scope_mode" in raw and str(raw.get("scope_mode", "off")).lower() in SCOPE_MODES:
        cfg["scope_mode"] = str(raw["scope_mode"]).lower()
    _clamp_float("hw_shutter", -1.0, 0.5, 5)
    if "hw_shutter_180" in raw:
        cfg["hw_shutter_180"] = bool(raw["hw_shutter_180"])
    _clamp_float("hw_ev_bias", -2.0, 2.0, 2)
    if "hw_af_lock" in raw:
        cfg["hw_af_lock"] = bool(raw["hw_af_lock"])
    if "rec_codec" in raw and str(raw.get("rec_codec", "hevc_nvenc")).lower() in ("hevc_nvenc", "h264_nvenc", "libx264"):
        cfg["rec_codec"] = str(raw["rec_codec"]).lower()
    _clamp_int("rec_bitrate_mbps", 15, 120)
    if "rec_container" in raw and str(raw.get("rec_container", "mkv")).lower() in ("mkv", "mp4"):
        cfg["rec_container"] = str(raw["rec_container"]).lower()
    return cfg

def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    with _CONFIG_LOCK:
        if not path.exists():
            return copy.deepcopy(DEFAULT_CONFIG)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            return sanitize_config(data)
        except Exception:
            return copy.deepcopy(DEFAULT_CONFIG)

def save_config(cfg: dict[str, Any], path: Path = CONFIG_PATH) -> None:
    clean = sanitize_config(cfg)
    with _CONFIG_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        payload = json.dumps(clean, indent=2, ensure_ascii=True) + "\n"
        for attempt in range(4):
            try:
                tmp.write_text(payload, encoding="utf-8")
                tmp.replace(path)
                return
            except PermissionError:
                if attempt == 3:
                    path.write_text(payload, encoding="utf-8")
                    return
                time.sleep(0.02)

class OpticalImageProcessor:

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lut_key: tuple[Any, ...] = ()
        self._lut_bgr: np.ndarray | None = None
        self._sat_val: float = 1.0
        self._sat_mat: np.ndarray | None = None
        self._filter_key: tuple[float, float] = (-1.0, -1.0)
        self._filter_kernel: np.ndarray | None = None
        self.cinema = CinemaColorEngine()

    def _get_lut(
        self,
        exposure_ev: float,
        brightness: int,
        contrast: float,
        gain: float,
        gamma: float,
        temperature: int,
    ) -> np.ndarray | None:
        key = (exposure_ev, brightness, contrast, gain, gamma, temperature)
        is_identity = (
            abs(exposure_ev) < 1e-3
            and brightness == 0
            and abs(contrast - 1.0) < 1e-3
            and abs(gain - 1.0) < 1e-3
            and abs(gamma - 1.0) < 1e-3
            and temperature == 0
        )
        if is_identity:
            return None

        with self._lock:
            if self._lut_key == key and self._lut_bgr is not None:
                return self._lut_bgr

            x = np.linspace(0.0, 1.0, 256, dtype=np.float32)
            ev_mul = float(2.0 ** exposure_ev)
            if abs(ev_mul - 1.0) > 1e-4 or abs(gain - 1.0) > 1e-4:
                lin = np.power(x, 2.2) * ev_mul * gain
                lin = lin / (1.0 + 0.18 * np.maximum(0.0, lin - 0.85))
                x = np.power(np.clip(lin, 0.0, 1.0), 1.0 / 2.2)

            if abs(gamma - 1.0) > 1e-3:
                x = np.power(np.clip(x, 0.0, 1.0), 1.0 / max(0.2, gamma))

            if abs(contrast - 1.0) > 1e-3:
                x = (x - 0.5) * contrast + 0.5

            if brightness != 0:
                x = x + (brightness / 255.0)

            base = np.clip(x * 255.0, 0.0, 255.0)
            temp_shift = temperature * 0.45
            b_lut = np.clip(base - temp_shift, 0, 255).astype(np.uint8)
            g_lut = np.clip(base, 0, 255).astype(np.uint8)
            r_lut = np.clip(base + temp_shift, 0, 255).astype(np.uint8)

            lut = np.dstack([b_lut, g_lut, r_lut]).reshape(256, 1, 3)
            self._lut_key = key
            self._lut_bgr = lut
            return lut

    def process(self, bgr: np.ndarray, cfg: dict[str, Any], target_w: int, target_h: int) -> np.ndarray:
        rot = int(cfg.get("rotation", 0))
        if rot == 90:
            bgr = cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
        elif rot == 180:
            bgr = cv2.rotate(bgr, cv2.ROTATE_180)
        elif rot == 270:
            bgr = cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)

        if cfg.get("mirror"):
            bgr = cv2.flip(bgr, 1)

        fit_mode = cfg.get("fit_mode", "cover")
        bgr = fit_frame_to_target(bgr, target_w, target_h, fit_mode)

        lut = self._get_lut(
            float(cfg.get("exposure_ev", 0.0)),
            int(cfg.get("brightness", 0)),
            float(cfg.get("contrast", 1.0)),
            float(cfg.get("gain", 1.0)),
            float(cfg.get("gamma", 1.0)),
            int(cfg.get("temperature", 0)),
        )
        if lut is not None:
            bgr = cv2.LUT(bgr, lut)

        sat = float(cfg.get("saturation", 1.0))
        if abs(sat - 1.0) > 1e-2:
            with self._lock:
                if self._sat_mat is None or abs(self._sat_val - sat) > 1e-3:
                    bw, gw, rw = 0.0722, 0.7152, 0.2126
                    inv = 1.0 - sat
                    self._sat_mat = np.array(
                        [
                            [inv * bw + sat, inv * gw, inv * rw],
                            [inv * bw, inv * gw + sat, inv * rw],
                            [inv * bw, inv * gw, inv * rw + sat],
                        ],
                        dtype=np.float32,
                    )
                    self._sat_val = sat
                sat_mat = self._sat_mat
            bgr = cv2.transform(bgr, sat_mat)

        sharp = float(cfg.get("sharpness", 0.0))
        clarity = float(cfg.get("clarity", 0.0))
        if sharp > 0.01 or clarity > 0.01:
            bgr = apply_luma_unsharp(bgr, sharp, clarity)

        if self.cinema.is_active(cfg):
            bgr = self.cinema.process_bgr(bgr, cfg)

        return bgr

def fit_frame_to_target(bgr: np.ndarray, target_w: int, target_h: int, fit_mode: str = "cover") -> np.ndarray:
    sh, sw = bgr.shape[:2]
    if sw == target_w and sh == target_h:
        return bgr

    if fit_mode == "contain":
        scale = min(target_w / sw, target_h / sh)
        nw = max(2, int(round(sw * scale)))
        nh = max(2, int(round(sh * scale)))
        interp = cv2.INTER_AREA if (nw < sw or nh < sh) else cv2.INTER_LINEAR
        resized = cv2.resize(bgr, (nw, nh), interpolation=interp)
        canvas = np.full((target_h, target_w, 3), (10, 12, 16), dtype=np.uint8)
        ox = (target_w - nw) // 2
        oy = (target_h - nh) // 2
        canvas[oy : oy + nh, ox : ox + nw] = resized
        return canvas

    scale = max(target_w / sw, target_h / sh)
    nw = max(target_w, int(round(sw * scale)))
    nh = max(target_h, int(round(sh * scale)))
    interp = cv2.INTER_AREA if (nw < sw or nh < sh) else cv2.INTER_LINEAR
    resized = cv2.resize(bgr, (nw, nh), interpolation=interp)
    ox = max(0, (nw - target_w) // 2)
    oy = max(0, (nh - target_h) // 2)
    return np.ascontiguousarray(resized[oy : oy + target_h, ox : ox + target_w])
