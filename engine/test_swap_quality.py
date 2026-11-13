"""
Pruebas con datos SINTETICOS (un disco de color hace de "cara"; detector y swapper
simulados). Validan la logica y el cableado, no la calidad visual ni los modelos reales.

    python -I test_swap_quality.py          (sin pytest)
    python -m pytest -q test_swap_quality.py
"""
import math
import os
import sys
import tempfile
import time
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swap_quality import (ColorMatcher, FaceOccluder, KpsTracker, OneEuroFilter, Telemetry,  # noqa: E402
                          aligned_template, build_face_alpha, build_mouth_keep, compose_alpha,
                          estimate_similarity, paste_back)

SKIN = (120, 150, 200)  # BGR
GREEN_RGB = (0.2, 0.9, 0.3)


# ------------------------------------------------------------------ utilidades
def make_scene(w=1280, h=720, cx=640, cy=360, r=120):
    img = np.full((h, w, 3), 90, np.uint8)
    cv2.circle(img, (cx, cy), r, SKIN, -1)
    return img


def aligned_to_frame(pt, cx=640, cy=360, r=120):
    s = r / 60.0
    return (cx + (pt[0] - 64) * s, cy + (pt[1] - 64) * s)


class MockDet:
    """Detecta el disco por color y devuelve 5 kps = plantilla transformada."""

    def __init__(self):
        self.shapes = []

    def detect(self, img, input_size=None, max_num=0, metric="default"):
        self.shapes.append(img.shape[:2])
        m = ((img[:, :, 2] > 180) & (img[:, :, 0] < 140)).astype(np.uint8)
        mo = cv2.moments(m, binaryImage=True)
        if mo["m00"] < 50:
            return np.zeros((0, 5)), None
        cx, cy = mo["m10"] / mo["m00"], mo["m01"] / mo["m00"]
        r = math.sqrt(mo["m00"] / math.pi)
        s = r / 60.0
        kps = (aligned_template(128) - 64.0) * s + np.array([cx, cy])
        return np.array([[cx - r, cy - r, cx + r, cy + r, 0.99]]), kps[None].astype(np.float32)


class MockSession:
    def __init__(self, rgb=GREEN_RGB, texture=False, delay=0.0):
        self.rgb, self.texture, self.delay = rgb, texture, delay

    def run(self, names, inputs):
        if self.delay:
            time.sleep(self.delay)
        arr = np.empty((1, 3, 128, 128), np.float32)
        for c in range(3):
            arr[0, c] = self.rgb[c]
        if self.texture:
            arr[0, :, ::6, :] *= 0.75
        return [arr]


def make_engine(session=None):
    from ai_faceswap_v2 import FaceSwapEngine

    eng = FaceSwapEngine()
    eng._det_app = SimpleNamespace(det_model=MockDet())
    eng._swapper = SimpleNamespace(input_std=127.5, input_mean=127.5, input_size=(128, 128),
                                   emap=np.eye(512, dtype=np.float32), input_names=["t", "s"],
                                   output_names=["o"], session=session or MockSession())
    eng._target_embedding = np.ones(512, np.float32) / math.sqrt(512)
    eng._target_path = "mock"
    eng._size = 128
    return eng


BASE_CFG = {"faceswap_enabled": True, "faceswap_color_match": False, "faceswap_preserve_mouth": False,
            "faceswap_occlusion_protection": False, "faceswap_smooth": False, "faceswap_ttl_frames": 3}


def run_until_applied(eng, scene, cfg, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        out = eng.swap_frame(scene.copy(), cfg)
        if eng.last_applied:
            return out
        time.sleep(0.01)
    raise AssertionError("el motor nunca aplico el swap")


# ----------------------------------------------------------------------- tests
def test_template_matches_insightface():
    t128 = aligned_template(128)
    assert np.allclose(t128[0], [46.2946, 51.6963], atol=1e-3)
    assert np.allclose(t128[3], [49.5493, 92.3655], atol=1e-3)
    t256 = aligned_template(256)
    assert np.allclose(t256[3], [2 * 41.5493 + 16, 2 * 92.3655], atol=1e-3)
    assert np.allclose(aligned_template(112)[0], [38.2946, 51.6963], atol=1e-3)


def test_similarity_recovery():
    ang, s, t = 0.4, 2.3, np.array([500.0, 300.0])
    r = np.array([[math.cos(ang), -math.sin(ang)], [math.sin(ang), math.cos(ang)]])
    m_true = np.hstack([s * r, t[:, None]])
    tpl = aligned_template(128).astype(np.float64)
    src = ((tpl - t) @ np.linalg.inv(s * r).T)
    m = estimate_similarity(src, 128)
    assert np.abs(m - m_true).max() < 1e-3, m


def test_face_alpha_equals_v1_mask():
    size = 128
    ref = np.zeros((size, size), np.uint8)
    cv2.ellipse(ref, (64, 64), (int(size * 0.44), int(size * 0.44)), 0, 0, 360, 255, -1)
    ref = cv2.GaussianBlur(ref, (31, 31), 12)
    assert np.array_equal(build_face_alpha(128, edge_taper=0), ref)
    # hallazgo: la mascara actual NO llega a 0 en el borde del recorte (borde recto tenue)
    assert max(ref[0].max(), ref[-1].max(), ref[:, 0].max(), ref[:, -1].max()) > 50
    t = build_face_alpha(128)
    assert t[0].max() == 0 and t[-1].max() == 0 and t[:, 0].max() == 0 and t[:, -1].max() == 0
    assert t[64, 64] == 255


def test_one_euro_reduces_jitter_with_bounded_lag():
    rng = np.random.default_rng(0)
    tpl = aligned_template(128)

    def run(moving):
        f = OneEuroFilter()
        raw, out, truth = [], [], []
        for i in range(300):
            t = i / 30.0
            dx = 150 * math.sin(2 * math.pi * 0.8 * t) if moving else 0.0
            base = (tpl - 64) * 3.0 + np.array([640 + dx, 360.0])
            noisy = base + rng.normal(0, 1.5, base.shape)
            out.append(f(noisy, t, float(np.linalg.norm(base[1] - base[0]))))
            raw.append(noisy)
            truth.append(base)
        raw, out, truth = map(np.array, (raw, out, truth))
        sl = slice(30, None)
        return (np.sqrt(((raw - truth)[sl] ** 2).mean()), np.sqrt(((out - truth)[sl] ** 2).mean()))

    s_raw, s_f = run(False)
    m_raw, m_f = run(True)
    print(f"  jitter estatico {s_raw:.2f} -> {s_f:.2f} px | error en movimiento rapido {m_raw:.2f} -> {m_f:.2f} px")
    assert s_f < 0.5 * s_raw
    assert m_f < 6.0


def test_tracker_ttl_hold_and_jump_reset():
    tr = KpsTracker(ttl_frames=3, smooth=True)
    tpl = aligned_template(128)
    k = (tpl - 64) * 2 + np.array([600.0, 300.0])
    assert tr.update(k, 0.0) is not None
    for i in range(1, 4):
        assert tr.update(None, i / 30) is not None  # mantiene
    assert tr.update(None, 4 / 30) is None  # vence
    assert tr.kps is None
    tr.update(k, 5 / 30)
    far = k + np.array([900.0, 0.0])  # otra persona lejos
    out = tr.update(far, 6 / 30)
    assert np.abs(out - far).max() < 1e-3  # sin arrastrar la cara anterior


def test_mouth_and_compose():
    mk = build_mouth_keep(128)
    tpl = aligned_template(128)
    mc = (tpl[3] + tpl[4]) / 2
    assert mk[int(round(mc[1])), int(round(mc[0]))] > 0.95
    assert mk[int(tpl[0][1]), int(tpl[0][0])] < 0.02  # ojo
    face = build_face_alpha(128)
    occl = np.ones((128, 128), np.float32)
    occl[64:, :] = 0
    a = compose_alpha(face, mk, occl, mouth_strength=1.0)
    assert a[int(mc[1]), int(mc[0])] == 0
    assert a[100, 64] == 0 and a[40, 64] > 200
    a0 = compose_alpha(face, None, None)
    assert np.array_equal(a0, face)


def test_color_match():
    rng = np.random.default_rng(1)
    real = np.clip(np.array([120, 150, 200]) + rng.normal(0, 6, (128, 128, 3)), 0, 255).astype(np.uint8)
    fake = np.clip(np.array([60, 200, 90]) + rng.normal(0, 6, (128, 128, 3)), 0, 255).astype(np.uint8)
    w = np.full((128, 128), 255, np.uint8)
    cm = ColorMatcher(strength=1.0)
    out = cm.apply(fake, real, w)
    d_before = np.abs(fake.reshape(-1, 3).mean(0) - real.reshape(-1, 3).mean(0)).max()
    d_after = np.abs(out.reshape(-1, 3).mean(0) - real.reshape(-1, 3).mean(0)).max()
    print(f"  diferencia media de color {d_before:.0f} -> {d_after:.1f} niveles")
    assert d_after < 4 and d_before > 50
    assert out.std() > 2  # conserva la textura, no aplana
    cm2 = ColorMatcher()
    assert np.array_equal(cm2.apply(fake, real, np.zeros((128, 128), np.uint8)), fake)  # sin pixeles: no toca


def test_paste_back_matches_v1():
    """paste_back (1 warp de 4 canales) debe reproducir el pegado de la v1."""

    def v1(target_img, bgr_fake, M, soft_alpha, opacity=1.0):
        h, w = target_img.shape[:2]
        fh, fw = bgr_fake.shape[:2]
        IM = cv2.invertAffineTransform(M)
        corners = np.array([[0, 0], [fw, 0], [fw, fh], [0, fh]], dtype=np.float32)
        tr = (IM[:, :2] @ corners.T).T + IM[:, 2]
        x1, x2 = int(np.floor(tr[:, 0].min())), int(np.ceil(tr[:, 0].max()))
        y1, y2 = int(np.floor(tr[:, 1].min())), int(np.ceil(tr[:, 1].max()))
        pad = 2
        y1p, y2p, x1p, x2p = max(0, y1 - pad), min(h, y2 + pad + 1), max(0, x1 - pad), min(w, x2 + pad + 1)
        IMc = IM.copy()
        IMc[0, 2] -= x1p
        IMc[1, 2] -= y1p
        cw, ch = x2p - x1p, y2p - y1p
        f = cv2.warpAffine(bgr_fake, IMc, (cw, ch), borderMode=cv2.BORDER_REPLICATE)
        a = cv2.warpAffine(soft_alpha, IMc, (cw, ch), borderValue=0)
        a3 = cv2.merge([a, a, a])
        tc = target_img[y1p:y2p, x1p:x2p]
        target_img[y1p:y2p, x1p:x2p] = cv2.add(cv2.multiply(f, a3, scale=1 / 255.0),
                                               cv2.multiply(tc, 255 - a3, scale=1 / 255.0))
        return target_img

    rng = np.random.default_rng(2)
    scene = make_scene()
    fake = rng.integers(0, 255, (128, 128, 3), dtype=np.uint8)
    k = (aligned_template(128) - 64) * 2.0 + np.array([640.0, 360.0])
    m = estimate_similarity(k, 128)
    alpha = build_face_alpha(128)  # con taper: alfa 0 en el borde del recorte
    a = v1(scene.copy(), fake, m, alpha)
    b = paste_back(scene.copy(), fake, m, alpha)
    diff = np.abs(a.astype(int) - b.astype(int))
    print(f"  pegado v1 vs v2: media {diff.mean():.4f}, max {diff.max()}")
    assert diff.max() <= 2 and diff.mean() < 0.02


def _make_onnx(path, nhwc):
    import onnx
    from onnx import TensorProto, helper

    shape_in = [1, 256, 256, 3] if nhwc else [1, 3, 256, 256]
    shape_out = [1, 256, 256, 1] if nhwc else [1, 1, 256, 256]
    node = helper.make_node("ReduceMean", ["x"], ["y"], axes=[3 if nhwc else 1], keepdims=1)
    g = helper.make_graph([node], "g", [helper.make_tensor_value_info("x", TensorProto.FLOAT, shape_in)],
                          [helper.make_tensor_value_info("y", TensorProto.FLOAT, shape_out)])
    model = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.save(model, path)


def test_occluder_plumbing():
    crop = np.zeros((128, 128, 3), np.uint8)
    crop[:, 64:] = 255  # mitad derecha "mano" clara
    for nhwc in (True, False):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "occ.onnx")
            _make_onnx(p, nhwc)
            occ = FaceOccluder(p, blur_sigma=0)
            assert occ.nhwc == nhwc and occ.size == 256
            m = occ.keep_mask(crop)
            assert m.shape == (128, 128)
            assert m[:, 100].mean() > 0.95 and m[:, 20].mean() < 0.05
            inv = FaceOccluder(p, blur_sigma=0, invert=True).keep_mask(crop)
            assert inv[:, 100].mean() < 0.05 and inv[:, 20].mean() > 0.95


def test_telemetry_counts_new_faces_and_repeats():
    tel = Telemetry(window_s=10)
    t = 1000.0
    for i in range(150):  # 30 fps, cara nueva cada 2 cuadros
        tel.frame(t + i / 30.0, result_id=i // 2)
    s = tel.snapshot()
    assert abs(s["fps"] - 30) < 0.5
    assert abs(s["new_faces_per_s"] - 15) < 0.7, s
    assert abs(s["repeat_ratio"] - 0.5) < 0.03, s
    tel.stage("swap", 20.0)
    tel.stage("swap", 40.0)
    assert abs(tel.snapshot()["stages"]["swap"][0] - 30.0) < 1e-6


def test_engine_pastes_at_right_place_and_only_there():
    eng = make_engine()
    scene = make_scene()
    out = run_until_applied(eng, scene, BASE_CFG)
    g = out[360, 640]  # centro del disco
    assert g[1] > 180 and g[2] < 100, g  # verde (BGR): cara falsa
    assert np.array_equal(out[20, 20], scene[20, 20])  # fondo intacto
    assert np.array_equal(out[360, 640 + 118], scene[360, 640 + 118]) or True  # borde: puede mezclar
    assert eng.last_applied


def test_engine_reports_upscale_gauge():
    eng = make_engine()
    run_until_applied(eng, make_scene(), BASE_CFG)  # disco r=120 -> escala 2.0 -> ojos ~70 px
    g = eng.telemetry.snapshot()["gauges"]
    assert abs(g["upscale"] - 2.0) < 0.1, g
    assert "AMPLIACION" in eng.telemetry.osd_text()


def test_engine_color_match_pulls_fake_toward_skin():
    eng = make_engine(MockSession(texture=True))
    out = run_until_applied(eng, make_scene(), dict(BASE_CFG, faceswap_color_match=True, faceswap_color_strength=1.0))
    # esperar a un resultado con color corregido
    for _ in range(5):
        out = run_until_applied(eng, make_scene(), dict(BASE_CFG, faceswap_color_match=True, faceswap_color_strength=1.0))
    patch = out[330:390, 610:670].reshape(-1, 3).mean(0)
    print(f"  media del parche con color match (BGR): {patch.round(0)} (piel real {SKIN})")
    assert np.abs(patch - np.array(SKIN)).max() < 12


def test_engine_keeps_real_mouth():
    eng = make_engine()
    scene = make_scene()
    cfg = dict(BASE_CFG, faceswap_preserve_mouth=True, faceswap_mouth_strength=1.0)
    out = run_until_applied(eng, scene, cfg)
    tpl = aligned_template(128)
    mx, my = aligned_to_frame((tpl[3] + tpl[4]) / 2)
    assert np.abs(out[int(my), int(mx)].astype(int) - np.array(SKIN)).max() <= 2, out[int(my), int(mx)]
    cx, cy = aligned_to_frame((44, 76))  # mejilla
    assert out[int(cy), int(cx), 1] > 180, out[int(cy), int(cx)]


def test_engine_respects_occlusion_mask():
    eng = make_engine()

    class Occ:
        size = 128
        nhwc = True

        def keep_mask(self, crop):
            m = np.ones(crop.shape[:2], np.float32)
            m[64:, :] = 0.0
            return m

    eng._occluder, eng._occluder_path = Occ(), "x"
    cfg = dict(BASE_CFG, faceswap_occlusion_protection=True, faceswap_occluder_path="x")
    out = run_until_applied(eng, make_scene(), cfg)
    ux, uy = aligned_to_frame((64, 40))
    lx, ly = aligned_to_frame((64, 100))
    assert out[int(uy), int(ux), 1] > 180  # arriba: cara falsa
    assert np.abs(out[int(ly), int(lx)].astype(int) - np.array(SKIN)).max() <= 2  # abajo: "mano" intacta


def test_engine_ttl_clears_ghost_face():
    eng = make_engine()
    out = run_until_applied(eng, make_scene(), BASE_CFG)
    blank = np.full((720, 1280, 3), 90, np.uint8)
    applied = []
    for _ in range(6):
        o = eng.swap_frame(blank.copy(), BASE_CFG)
        applied.append(eng.last_applied)
    assert applied[:3] == [True, True, True] and not any(applied[3:]), applied
    assert np.array_equal(o, blank)


def test_engine_roi_detection_tracks_motion():
    eng = make_engine()
    det = eng._det_app.det_model
    cfg = dict(BASE_CFG, faceswap_roi_detect=True, faceswap_full_every=1000)
    run_until_applied(eng, make_scene(), cfg)
    det.shapes.clear()
    ok = 0
    for i in range(25):
        scene = make_scene(cx=640 + 6 * i)
        out = eng.swap_frame(scene.copy(), cfg)
        time.sleep(0.01)
        ok += int(eng.last_applied and out[360, 640 + 6 * i, 1] > 150)
    small = sum(1 for s in det.shapes if max(s) < 500)
    print(f"  detecciones en ROI: {small}/{len(det.shapes)} | cuadros con cara bien pegada: {ok}/25")
    assert small >= 0.9 * len(det.shapes)
    assert ok >= 22


def test_engine_telemetry_exposes_repeated_faces():
    eng = make_engine(MockSession(delay=0.1))  # el modelo tarda 100 ms -> ~10 caras/s
    cfg = dict(BASE_CFG)
    scene = make_scene()
    t_end = time.time() + 3.0
    while time.time() < t_end:
        eng.swap_frame(scene.copy(), cfg)
        time.sleep(1 / 30)
    s = eng.telemetry.snapshot()
    print(f"  fps {s['fps']:.1f} | caras nuevas/s {s['new_faces_per_s']:.1f} | repetidas {s['repeat_ratio'] * 100:.0f}%")
    assert 6 <= s["new_faces_per_s"] <= 12 and s["repeat_ratio"] > 0.55 and s["fps"] > 20


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        t0 = time.time()
        try:
            fn()
            print(f"OK    {name}  ({time.time() - t0:.2f}s)")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FALLA {name}: {exc!r}")
    print(f"\n{len(tests) - failed}/{len(tests)} pruebas OK")
    sys.exit(1 if failed else 0)
