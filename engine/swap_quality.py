"""
swap_quality.py - bloques de calidad para face swap EN VIVO (NumPy + OpenCV).

Piezas independientes del modelo de swap, cada una con interruptor propio:

  * align_face / aligned_template   alineacion identica a insightface (arcface)
  * OneEuroFilter / KpsTracker      suavizado de landmarks + vencimiento (TTL)
  * build_face_alpha                mascara elíptica difusa (igual a la actual)
  * build_mouth_keep                conserva la BOCA REAL del operador
  * compose_alpha                   cara * (1-boca) * oclusion
  * ColorMatcher                    transferencia de color LAB con EMA
  * paste_back                      pegado afin con alfa por cuadro
  * FaceOccluder                    envoltorio ONNX para XSeg / occluder
  * Telemetry                       fps real, caras NUEVAS/s, % repetidas, p95

Sin dependencias de insightface ni de skimage. Probado con datos sintéticos
(ver test_swap_quality.py); NO probado con modelos reales.
"""
from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional, Tuple

import cv2
import numpy as np

# --------------------------------------------------------------------------
# Alineacion (misma plantilla y misma estimacion que insightface face_align)
# --------------------------------------------------------------------------
_ARCFACE_DST = np.array(
    [
        [38.2946, 51.6963],  # ojo izquierdo (de la imagen)
        [73.5318, 51.5014],  # ojo derecho
        [56.0252, 71.7366],  # nariz
        [41.5493, 92.3655],  # comisura izquierda
        [70.7299, 92.2041],  # comisura derecha
    ],
    dtype=np.float32,
)


def aligned_template(size: int) -> np.ndarray:
    """Plantilla de 5 puntos para un recorte alineado de `size` px.

    Replica insightface.utils.face_align.estimate_norm (modo arcface):
    multiplos de 112 -> sin desplazamiento; multiplos de 128 -> x + 8*ratio.
    """
    if size % 112 == 0:
        ratio, diff_x = size / 112.0, 0.0
    else:
        ratio, diff_x = size / 128.0, 8.0 * (size / 128.0)
    dst = _ARCFACE_DST * ratio
    dst = dst.copy()
    dst[:, 0] += diff_x
    return dst.astype(np.float32)


def estimate_similarity(kps: np.ndarray, size: int) -> np.ndarray:
    """Matriz afin 2x3 (similitud por minimos cuadrados, Umeyama) kps -> plantilla."""
    src = np.asarray(kps, dtype=np.float64).reshape(5, 2)
    dst = aligned_template(size).astype(np.float64)
    mu_s, mu_d = src.mean(0), dst.mean(0)
    sc, dc = src - mu_s, dst - mu_d
    cov = dc.T @ sc / len(src)
    u, s, vt = np.linalg.svd(cov)
    d = np.sign(np.linalg.det(u) * np.linalg.det(vt))
    if d == 0:
        d = 1.0
    dmat = np.diag([1.0, d])
    rot = u @ dmat @ vt
    var_s = (sc ** 2).sum() / len(src)
    scale = float((s * np.array([1.0, d])).sum() / max(var_s, 1e-9))
    t = mu_d - scale * rot @ mu_s
    m = np.zeros((2, 3), dtype=np.float64)
    m[:, :2] = scale * rot
    m[:, 2] = t
    return m.astype(np.float32)


def align_face(img: np.ndarray, kps: np.ndarray, size: int) -> Tuple[np.ndarray, np.ndarray]:
    m = estimate_similarity(kps, size)
    crop = cv2.warpAffine(img, m, (size, size), flags=cv2.INTER_LINEAR, borderValue=0)
    return crop, m


# --------------------------------------------------------------------------
# Suavizado temporal
# --------------------------------------------------------------------------
class OneEuroFilter:
    """One Euro Filter (Casiez 2012) para vectores.

    `scale` normaliza la velocidad al tamano de la cara, asi beta no depende de
    la resolucion: beta se mide en "caras por segundo".
    """

    def __init__(self, min_cutoff: float = 1.5, beta: float = 6.0, d_cutoff: float = 1.0):
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self.reset()

    def reset(self) -> None:
        self._x: Optional[np.ndarray] = None
        self._dx: Optional[np.ndarray] = None
        self._t: Optional[float] = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(cutoff, 1e-6))
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x: np.ndarray, t: float, scale: float = 1.0) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if self._x is None:
            self._x, self._dx, self._t = x.copy(), np.zeros_like(x), t
            return x.copy()
        dt = max(t - self._t, 1e-3)
        dx = (x - self._x) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        dx_hat = a_d * dx + (1.0 - a_d) * self._dx
        speed = float(np.linalg.norm(dx_hat.reshape(-1, 2), axis=1).mean()) / max(scale, 1e-6)
        cutoff = self.min_cutoff + self.beta * speed
        a = self._alpha(cutoff, dt)
        x_hat = a * x + (1.0 - a) * self._x
        self._x, self._dx, self._t = x_hat, dx_hat, t
        return x_hat.copy()


class KpsTracker:
    """Suaviza los 5 landmarks y VENCE el rostro si deja de detectarse.

    - Sin deteccion: mantiene el ultimo valor hasta `ttl_frames` y luego devuelve
      None (el codigo original nunca vencia: dejaba una cara "fantasma" pegada).
    - Salto grande (otra persona / falso positivo): reinicia el filtro.
    """

    def __init__(self, ttl_frames: int = 6, min_cutoff: float = 1.5, beta: float = 6.0,
                 d_cutoff: float = 1.0, reset_jump: float = 1.5, smooth: bool = True):
        self.ttl_frames = int(ttl_frames)
        self.reset_jump = float(reset_jump)
        self.smooth = bool(smooth)
        self.filter = OneEuroFilter(min_cutoff, beta, d_cutoff)
        self.kps: Optional[np.ndarray] = None
        self.misses = 0

    def configure(self, ttl_frames=None, min_cutoff=None, beta=None, smooth=None) -> None:
        if ttl_frames is not None:
            self.ttl_frames = int(ttl_frames)
        if min_cutoff is not None:
            self.filter.min_cutoff = float(min_cutoff)
        if beta is not None:
            self.filter.beta = float(beta)
        if smooth is not None:
            self.smooth = bool(smooth)

    def reset(self) -> None:
        self.filter.reset()
        self.kps = None
        self.misses = 0

    @staticmethod
    def face_scale(kps: np.ndarray) -> float:
        return float(np.linalg.norm(np.asarray(kps)[1] - np.asarray(kps)[0]))

    def update(self, kps: Optional[np.ndarray], t: float) -> Optional[np.ndarray]:
        if kps is None:
            if self.kps is None:
                return None
            self.misses += 1
            if self.misses > self.ttl_frames:
                self.reset()
                return None
            return self.kps
        kps = np.asarray(kps, dtype=np.float32).reshape(5, 2)
        scale = max(self.face_scale(kps), 1.0)
        if self.kps is not None:
            jump = float(np.linalg.norm(kps.mean(0) - self.kps.mean(0)))
            if jump > self.reset_jump * scale * (1 + self.misses):
                self.filter.reset()
        self.misses = 0
        out = self.filter(kps, t, scale) if self.smooth else kps.astype(np.float64)
        self.kps = out.astype(np.float32)
        return self.kps


# --------------------------------------------------------------------------
# Mascaras
# --------------------------------------------------------------------------
def build_face_alpha(size: int = 128, radius: float = 0.44, blur: float = 0.242,
                     sigma: float = 0.09375, edge_taper: float = 0.06) -> np.ndarray:
    """Elipse difusa uint8.

    Con edge_taper=0 es IDENTICA a la mascara actual (31x31, sigma 12). Esa mascara
    NO llega a 0 en el borde del recorte alineado (queda en ~40 %, por el reflejo del
    GaussianBlur), lo que deja un borde recto tenue alrededor de la cara pegada.
    edge_taper > 0 la lleva a 0 en los ultimos edge_taper*size pixeles.
    """
    mask = np.zeros((size, size), np.uint8)
    axes = (int(size * radius), int(size * radius))
    cv2.ellipse(mask, (size // 2, size // 2), axes, 0, 0, 360, 255, -1)
    k = int(size * blur) | 1
    a = cv2.GaussianBlur(mask, (k, k), size * sigma)
    if edge_taper > 0:
        n = max(int(size * edge_taper), 1)
        d = np.minimum(np.arange(size), size - 1 - np.arange(size)).astype(np.float32)
        r = np.clip(d / n, 0.0, 1.0)
        r = r * r * (3.0 - 2.0 * r)
        a = (a.astype(np.float32) * r[:, None] * r[None, :] + 0.5).astype(np.uint8)
    return a


def build_mouth_keep(size: int = 128, width_scale: float = 1.45, height_ratio: float = 0.72,
                     feather: float = 0.045, mouth_kps: Optional[np.ndarray] = None) -> np.ndarray:
    """Mascara float32 [0,1] en espacio alineado: 1 = conservar la boca REAL.

    Si se pasan `mouth_kps` (2 puntos [ml, mr] proyectados en el espacio alineado),
    la elipse sigue dinamicamente la posicion y angulo de la boca real del usuario,
    evitando que se desplace a la mejilla cuando se gira la cabeza o se abre la mandibula.
    """
    if mouth_kps is not None and len(mouth_kps) >= 2:
        ml = np.asarray(mouth_kps[0], dtype=np.float32)
        mr = np.asarray(mouth_kps[1], dtype=np.float32)
    else:
        tpl = aligned_template(size)
        ml, mr = tpl[3], tpl[4]
    cx, cy = (ml + mr) / 2.0
    half_w = float(np.linalg.norm(mr - ml)) * width_scale / 2.0
    half_h = half_w * height_ratio
    angle = float(np.degrees(np.arctan2(mr[1] - ml[1], mr[0] - ml[0])))
    mask = np.zeros((size, size), np.uint8)
    cv2.ellipse(mask, (int(round(cx)), int(round(cy))), (int(max(half_w, 4.0)), int(max(half_h, 3.0))),
                angle, 0, 360, 255, -1)
    sig = max(size * feather, 0.5)
    k = int(sig * 6) | 1
    mask = cv2.GaussianBlur(mask, (k, k), sig)
    return mask.astype(np.float32) / 255.0


def compose_alpha(face_alpha_u8: np.ndarray, mouth_keep: Optional[np.ndarray] = None,
                  occl_keep: Optional[np.ndarray] = None, mouth_strength: float = 1.0) -> np.ndarray:
    """alfa final = cara * (1 - fuerza*boca_real) * visible_sin_oclusion  (uint8)."""
    a = face_alpha_u8.astype(np.float32)
    if mouth_keep is not None and mouth_strength > 0:
        a *= 1.0 - float(mouth_strength) * mouth_keep
    if occl_keep is not None:
        a *= occl_keep
    return np.clip(a, 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------
# Color
# --------------------------------------------------------------------------
class ColorMatcher:
    """Reinhard en LAB sobre la region que de verdad se va a pegar.

    Se calcula en el espacio alineado entre el recorte REAL y el falso del mismo
    cuadro (dentro del worker, fuera del camino critico) y las estadisticas se
    suavizan con EMA para que no parpadee.
    """

    def __init__(self, ema: float = 0.6, strength: float = 0.9,
                 gain_clip: Tuple[float, float] = (0.7, 1.4), min_pixels: int = 200):
        self.ema, self.strength = float(ema), float(strength)
        self.gain_clip, self.min_pixels = gain_clip, int(min_pixels)
        self._stats: Optional[Tuple[np.ndarray, ...]] = None

    def reset(self) -> None:
        self._stats = None

    def apply(self, fake_bgr: np.ndarray, real_bgr: np.ndarray, weight_u8: np.ndarray) -> np.ndarray:
        sel = weight_u8 > 128
        if int(sel.sum()) < self.min_pixels:
            return fake_bgr
        fl = cv2.cvtColor(fake_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
        rl = cv2.cvtColor(real_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
        fp, rp = fl[sel], rl[sel]
        cur = (fp.mean(0), fp.std(0) + 1e-3, rp.mean(0), rp.std(0) + 1e-3)
        if self._stats is None:
            self._stats = cur
        else:
            e = self.ema
            self._stats = tuple(e * o + (1 - e) * n for o, n in zip(self._stats, cur))
        mf, sf, mr, sr = self._stats
        gain = np.clip(sr / sf, self.gain_clip[0], self.gain_clip[1])
        target = (fl - mf) * gain + mr
        out = fl + self.strength * (target - fl)
        out_bgr = cv2.cvtColor(out.astype(np.float32), cv2.COLOR_LAB2BGR)
        return np.clip(out_bgr * 255.0 + 0.5, 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------
# Pegado
# --------------------------------------------------------------------------
def paste_back(target: np.ndarray, fake: np.ndarray, m: np.ndarray, alpha_u8: np.ndarray,
               opacity: float = 1.0, interp: int = cv2.INTER_LINEAR) -> np.ndarray:
    """Pega `fake` (alineado) sobre `target` in-place usando la inversa de `m`.

    Una sola warpAffine de 4 canales (BGR + alfa) restringida al bbox de la cara.
    `alpha_u8` debe tener el mismo tamano que `fake`.
    """
    h, w = target.shape[:2]
    fh, fw = fake.shape[:2]
    im = cv2.invertAffineTransform(m)
    corners = np.array([[0, 0], [fw, 0], [fw, fh], [0, fh]], dtype=np.float32)
    tr = (im[:, :2] @ corners.T).T + im[:, 2]
    x1, x2 = int(np.floor(tr[:, 0].min())), int(np.ceil(tr[:, 0].max()))
    y1, y2 = int(np.floor(tr[:, 1].min())), int(np.ceil(tr[:, 1].max()))
    pad = 2
    y1p, y2p = max(0, y1 - pad), min(h, y2 + pad + 1)
    x1p, x2p = max(0, x1 - pad), min(w, x2 + pad + 1)
    if x1p >= x2p or y1p >= y2p:
        return target
    im_c = im.copy()
    im_c[0, 2] -= x1p
    im_c[1, 2] -= y1p
    cw, ch = x2p - x1p, y2p - y1p
    src = cv2.merge([fake[:, :, 0], fake[:, :, 1], fake[:, :, 2], alpha_u8])
    warped = cv2.warpAffine(src, im_c, (cw, ch), flags=interp,
                            borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    a = warped[:, :, 3]
    if opacity < 0.99:
        a = (a.astype(np.float32) * opacity).astype(np.uint8)
    a3 = cv2.merge([a, a, a])
    roi = target[y1p:y2p, x1p:x2p]
    roi[...] = cv2.add(cv2.multiply(warped[:, :, :3], a3, scale=1.0 / 255.0),
                       cv2.multiply(roi, 255 - a3, scale=1.0 / 255.0))
    return target


# --------------------------------------------------------------------------
# Oclusion (XSeg / occluder ONNX)
# --------------------------------------------------------------------------
class FaceOccluder:
    """Envoltorio de un ONNX de oclusion facial (xseg_1/2/3, face_occluder...).

    Devuelve float32 [0,1] del tamano del recorte pedido: 1 = cara visible (se
    pega), 0 = tapada por mano/producto (se deja el pixel real).
    Detecta el layout (NHWC/NCHW) y el tamano de entrada del propio modelo.
    VERIFIQUE la polaridad con una foto con la mano delante: si sale invertida,
    use invert=True.
    """

    def __init__(self, model_path: str, providers=None, invert: bool = False,
                 blur_sigma: float = 2.0, default_size: int = 256):
        import onnxruntime as ort  # import local: el modulo sirve sin ORT

        self.sess = ort.InferenceSession(model_path, providers=providers or ["CPUExecutionProvider"])
        inp = self.sess.get_inputs()[0]
        shp = list(inp.shape)
        self.nhwc = (len(shp) == 4 and shp[-1] == 3) or not (len(shp) == 4 and shp[1] == 3)
        hw = (shp[1:3] if self.nhwc else shp[2:4]) if len(shp) == 4 else [None, None]
        self.size = int(hw[0]) if isinstance(hw[0], int) else int(default_size)
        self.in_name = inp.name
        self.fp16 = "float16" in inp.type
        self.invert, self.blur_sigma = bool(invert), float(blur_sigma)

    def keep_mask(self, crop_bgr: np.ndarray) -> np.ndarray:
        h, w = crop_bgr.shape[:2]
        x = cv2.resize(crop_bgr, (self.size, self.size), interpolation=cv2.INTER_AREA)
        x = x.astype(np.float32) / 255.0
        x = x[None] if self.nhwc else x.transpose(2, 0, 1)[None]
        x = np.ascontiguousarray(x.astype(np.float16) if self.fp16 else x)
        y = np.asarray(self.sess.run(None, {self.in_name: x})[0], dtype=np.float32)
        y = np.squeeze(y)
        if y.ndim == 3:  # canales: tomar el primero segun el layout
            y = y[..., 0] if y.shape[-1] in (1, 2) and self.nhwc else y[0]
        y = np.clip(y, 0.0, 1.0)
        if self.invert:
            y = 1.0 - y
        if self.blur_sigma > 0:
            y = cv2.GaussianBlur(y, (0, 0), self.blur_sigma * self.size / 256.0)
        if y.shape[:2] != (h, w):
            y = cv2.resize(y, (w, h), interpolation=cv2.INTER_LINEAR)
        return np.clip(y, 0.0, 1.0)


# --------------------------------------------------------------------------
# Telemetria (para dejar de escribir "NO MEDIDO")
# --------------------------------------------------------------------------
class Telemetry:
    """Mide lo que importa en vivo: fps real, caras NUEVAS/s, % repetidas, ms p95."""

    def __init__(self, window_s: float = 5.0, keep: int = 1500):
        self.window_s = float(window_s)
        self._lock = threading.Lock()
        self._frames: Deque[float] = deque()
        self._used: Deque[Tuple[float, int]] = deque()
        self._stage: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=keep))
        self._gauge: Dict[str, float] = {}

    def gauge(self, name: str, value: float) -> None:
        """Valor instantaneo (ultimo): p. ej. ampliacion del swap."""
        with self._lock:
            self._gauge[name] = float(value)

    def frame(self, t: Optional[float] = None, result_id: Optional[int] = None) -> None:
        t = time.monotonic() if t is None else t
        with self._lock:
            self._frames.append(t)
            if result_id is not None:
                self._used.append((t, int(result_id)))
            lim = t - self.window_s
            while self._frames and self._frames[0] < lim:
                self._frames.popleft()
            while self._used and self._used[0][0] < lim:
                self._used.popleft()

    def stage(self, name: str, ms: float) -> None:
        with self._lock:
            self._stage[name].append(float(ms))

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            n = len(self._frames)
            span = (self._frames[-1] - self._frames[0]) if n > 1 else 0.0
            fps = (n - 1) / span if span > 0 else 0.0
            ids = [r for _, r in self._used]
            new = sum(1 for i in range(1, len(ids)) if ids[i] != ids[i - 1])
            new_per_s = new / span if span > 0 else 0.0
            repeat = 1.0 - new / (len(ids) - 1) if len(ids) > 1 else 0.0
            stages = {}
            for k, v in self._stage.items():
                if v:
                    arr = np.fromiter(v, dtype=np.float64)
                    stages[k] = (float(arr.mean()), float(np.percentile(arr, 95)))
            gauges = dict(self._gauge)
        return {"fps": fps, "new_faces_per_s": new_per_s, "repeat_ratio": max(0.0, repeat),
                "stages": stages, "gauges": gauges}

    def osd_text(self) -> str:
        s = self.snapshot()
        st = s["stages"]
        parts = [f"VIDEO {s['fps']:.1f}", f"CARAS NUEVAS {s['new_faces_per_s']:.1f}/s",
                 f"REPETIDAS {s['repeat_ratio'] * 100:.0f}%"]
        for k in ("process", "detect", "mask", "paste", "sink", "swap"):
            if k in st:
                parts.append(f"{k} {st[k][0]:.1f}/p95 {st[k][1]:.1f}ms")
        g = s["gauges"]
        if "upscale" in g:
            parts.append(f"AMPLIACION x{g['upscale']:.1f} (ideal <2.5)")
        return " | ".join(parts)


def draw_osd(frame: np.ndarray, text: str) -> np.ndarray:
    cv2.putText(frame, text, (24, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4, cv2.LINE_AA)
    cv2.putText(frame, text, (24, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 200), 2, cv2.LINE_AA)
    return frame
