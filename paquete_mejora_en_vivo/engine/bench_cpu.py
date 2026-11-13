"""Costo de CPU de los bloques nuevos a 2560x1440 (sin inferencia de modelos).
   python -I bench_cpu.py     -> pegue la salida en el informe; mida en SU maquina."""
import sys, os, time, platform
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2, numpy as np
from swap_quality import *

H, W, R = 1440, 2560, 210
frame = np.full((H, W, 3), 90, np.uint8); cv2.circle(frame, (1280, 720), R, (120, 150, 200), -1)
frame += np.random.default_rng(0).integers(0, 6, frame.shape, dtype=np.uint8)
kps = ((aligned_template(128) - 64) * (R / 60.0) + np.array([1280.0, 720.0])).astype(np.float32)
fake = np.random.default_rng(1).integers(0, 255, (128, 128, 3), dtype=np.uint8)
alpha_face = build_face_alpha(128); mouth = build_mouth_keep(128)
occl = np.ones((128, 128), np.float32)
cm = ColorMatcher(); tel = Telemetry()
_, M = align_face(frame, kps, 128)

def bench(name, fn, n=300):
    for _ in range(10): fn()
    ts = []
    for _ in range(n):
        t = time.perf_counter(); fn(); ts.append((time.perf_counter() - t) * 1000)
    ts = np.array(ts); print(f"{name:<52} mediana {np.median(ts):6.2f} ms   p95 {np.percentile(ts, 95):6.2f} ms")

print(f"CPU de pruebas: {platform.processor() or platform.machine()} | nucleos: {os.cpu_count()} | cv2 {cv2.__version__} | cuadro {W}x{H}")
roi = frame[720-336:720+336, 1280-336:1280+336]
bench("v1: resize 2560->640 INTER_LINEAR (deteccion)", lambda: cv2.resize(frame, (640, 360), interpolation=cv2.INTER_LINEAR))
bench("v2: resize 2560->640 INTER_AREA (deteccion completa)", lambda: cv2.resize(frame, (640, 360), interpolation=cv2.INTER_AREA))
bench("v2: ROI 672x672 -> 320 (lo hace SCRFD por dentro)", lambda: cv2.resize(roi, (320, 320), interpolation=cv2.INTER_LINEAR))
bench("align_face 128 desde 1440p", lambda: align_face(frame, kps, 128))
bench("align_face 256 desde 1440p (entrada del ocluder)", lambda: align_face(frame, kps, 256))
bench("compose_alpha (cara + boca + oclusion)", lambda: compose_alpha(alpha_face, mouth, occl, 0.9))
bench("ColorMatcher.apply 128x128 (en el worker)", lambda: cm.apply(fake, fake[::-1].copy(), np.full((128, 128), 255, np.uint8)))
alpha = compose_alpha(alpha_face, mouth, occl, 0.9)
bench("paste_back, cara de 420 px, INTER_LINEAR", lambda: paste_back(frame, fake, M, alpha, 1.0, cv2.INTER_LINEAR))
bench("paste_back, cara de 420 px, INTER_CUBIC", lambda: paste_back(frame, fake, M, alpha, 1.0, cv2.INTER_CUBIC))
bench("Telemetry.frame + 3 stage", lambda: (tel.frame(None, 1), tel.stage('a', 1.0), tel.stage('b', 1.0), tel.stage('c', 1.0)))
print("\nCamino critico CPU nuevo (align128 + compose + paste linear), sin modelos:")
def crit():
    a, m = align_face(frame, kps, 128); al = compose_alpha(alpha_face, mouth, occl, 0.9); paste_back(frame, fake, m, al)
bench("  total", crit)
