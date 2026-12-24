from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

import av
import numpy as np

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from cinema_pipeline import (
    CINEMA_PROFILES,
    SCOPE_MODES,
    CinemaColorEngine,
    apply_3d_lut_bgr,
    apply_cinema_scopes,
    apply_luma_unsharp,
    build_procedural_3d_lut,
    ensure_default_luts,
    parse_cube_lut,
)
from cinema_recorder import CinemaRecorder
from config_store import DEFAULT_CONFIG, ROOT_DIR, sanitize_config
from webcam_core import is_optical_identity


def _make_test_frame(w: int = 1920, h: int = 1080) -> np.ndarray:
    x = np.linspace(0, 255, w, dtype=np.uint8)
    y = np.linspace(0, 255, h, dtype=np.uint8)
    b = np.broadcast_to(x[None, :], (h, w))
    g = np.broadcast_to(y[:, None], (h, w))
    r = np.clip((b.astype(np.uint16) + g.astype(np.uint16)) // 2, 0, 255).astype(np.uint8)
    frame = np.dstack([b, g, r])
    # Add a bright highlight patch for zebra/halation testing and a sharp square for peaking
    frame[100:260, 100:260] = (250, 250, 252)
    frame[400:600, 700:950] = (95, 130, 195)  # Skin-like BGR patch
    return np.ascontiguousarray(frame)


class TestCinemaPipeline(unittest.TestCase):
    def test_default_luts_generated_and_parseable(self) -> None:
        luts_dir = ROOT_DIR / "luts"
        created = ensure_default_luts(luts_dir)
        self.assertIn("sony_scinetone", created)
        self.assertIn("kodak_2383", created)
        self.assertIn("iphone_pro", created)
        for name, path in created.items():
            self.assertTrue(path.is_file(), f"Missing LUT {name} at {path}")
            size, arr = parse_cube_lut(path)
            self.assertEqual(size, 17)
            self.assertEqual(arr.shape, (17, 17, 17, 3))
            self.assertEqual(arr.dtype, np.float32)
            self.assertTrue(np.isfinite(arr).all())
            self.assertGreaterEqual(float(arr.min()), 0.0)
            self.assertLessEqual(float(arr.max()), 1.0)

    def test_exact_trilinear_lut_identity(self) -> None:
        size = 9
        axis = np.linspace(0.0, 1.0, size, dtype=np.float32)
        bb, gg, rr = np.meshgrid(axis, axis, axis, indexing="ij")
        ident = np.stack([rr, gg, bb], axis=-1)
        frame = _make_test_frame(320, 180)
        out = apply_3d_lut_bgr(frame, ident, strength=1.0)
        diff = int(np.max(np.abs(out.astype(np.int16) - frame.astype(np.int16))))
        self.assertLessEqual(diff, 1)

    def test_all_cinema_profiles_and_perf(self) -> None:
        engine = CinemaColorEngine()
        frame = _make_test_frame(1920, 1080)
        for prof in CINEMA_PROFILES:
            if prof == "off":
                continue
            cfg = sanitize_config({"cinema_profile": prof, "lut_strength": 0.9})
            self.assertTrue(engine.is_active(cfg))
            # Warmup cache once
            _ = engine.process_bgr(frame, cfg)
            t0 = time.perf_counter()
            out = engine.process_bgr(frame, cfg)
            ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(out.shape, frame.shape)
            self.assertEqual(out.dtype, np.uint8)
            self.assertLess(ms, 80.0, f"Profile {prof} too slow: {ms:.1f} ms")
            print(f"[bench] profile={prof} 1080p={ms:.2f} ms")

    def test_denoise_tone_halation_grain_luma_unsharp(self) -> None:
        engine = CinemaColorEngine()
        frame = _make_test_frame(1280, 720)
        cfg = sanitize_config(
            {
                "cinema_profile": "sony_scinetone",
                "filmic_rolloff": 0.65,
                "shadows": 0.25,
                "highlights": -0.20,
                "vibrance": 1.25,
                "denoise": 0.50,
                "halation": 0.35,
                "film_grain": 0.25,
            }
        )
        out = engine.process_bgr(frame, cfg)
        self.assertEqual(out.shape, frame.shape)
        self.assertEqual(out.dtype, np.uint8)
        self.assertFalse(np.array_equal(out, frame))

        sharp = apply_luma_unsharp(frame, sharpness=0.8, clarity=0.6)
        self.assertEqual(sharp.shape, frame.shape)
        self.assertEqual(sharp.dtype, np.uint8)

    def test_optical_identity_respects_cinema(self) -> None:
        neutral = dict(DEFAULT_CONFIG)
        neutral.update(
            {
                "width": 1920,
                "height": 1080,
                "sharpness": 0.0,
                "clarity": 0.0,
                "cinema_profile": "off",
                "lut_path": "",
                "filmic_rolloff": 0.0,
                "shadows": 0.0,
                "highlights": 0.0,
                "vibrance": 1.0,
                "denoise": 0.0,
                "halation": 0.0,
                "film_grain": 0.0,
            }
        )
        self.assertTrue(is_optical_identity(neutral, 1920, 1080))
        for k, v in (
            ("cinema_profile", "sony_scinetone"),
            ("lut_path", "C:/some.cube"),
            ("denoise", 0.3),
            ("filmic_rolloff", 0.5),
            ("halation", 0.2),
            ("film_grain", 0.2),
        ):
            mod = dict(neutral)
            mod[k] = v
            self.assertFalse(is_optical_identity(mod, 1920, 1080), f"Expected False for {k}={v}")

    def test_cinema_scopes_all_modes(self) -> None:
        rgb = _make_test_frame(640, 360)[..., ::-1].copy()
        for mode in SCOPE_MODES:
            out = apply_cinema_scopes(rgb, mode)
            self.assertEqual(out.shape, rgb.shape)
            self.assertEqual(out.dtype, np.uint8)
            if mode == "off":
                self.assertTrue(np.array_equal(out, rgb))
            else:
                self.assertFalse(np.array_equal(out, rgb), f"Scope {mode} made no visual change")

    def test_nvenc_recorder_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec = CinemaRecorder(Path(tmp))
            res = rec.start(width=1280, height=720, fps=30, codec="hevc_nvenc", bitrate_mbps=30, container="mkv")
            self.assertTrue(res.get("ok"), f"Recorder failed to start: {res}")
            frame = _make_test_frame(1280, 720)
            for i in range(30):
                f = frame.copy()
                f[20:60, 20 + i * 8 : 60 + i * 8] = (40, 220, 90)
                rec.submit_bgr(f)
            stop_res = rec.stop()
            self.assertTrue(stop_res.get("ok"))
            last = stop_res["last"]
            out_path = Path(last["path"])
            self.assertTrue(out_path.is_file(), f"Recording missing: {out_path}")
            self.assertGreater(out_path.stat().st_size, 1024)
            print(f"[recorder] codec={last['codec_used']} frames={last['frames']} size={last['size_mb']}MB")

            decoded = 0
            with av.open(str(out_path)) as container:
                for _pkt_frame in container.decode(video=0):
                    decoded += 1
            self.assertGreaterEqual(decoded, 25, f"Expected >=25 decoded frames, got {decoded}")


if __name__ == "__main__":
    unittest.main()
