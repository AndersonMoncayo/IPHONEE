"""
iPhone Studio Camera - High-Performance Real-Time Neural Face Swap Engine
Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.
Lead Architect: Moncayo
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Optional, Tuple

import cv2
import numpy as np

LOG = logging.getLogger("DeepFaceIA")


def _setup_cuda_environment() -> None:
    """Configura las rutas dinamicas para CUDA y cuDNN en Windows."""
    cuda_paths = [
        r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v13.2\bin\x64",
        r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v13.0\bin\x64",
        r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.6\bin\x64",
        r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.4\bin\x64",
    ]
    for p in cuda_paths:
        if os.path.exists(p):
            try:
                os.add_dll_directory(p)
                os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
            except Exception:
                pass

    site_packages = Path(__file__).resolve().parent / "venv" / "Lib" / "site-packages"
    if site_packages.exists():
        for nvidia_dir in site_packages.glob("nvidia/*"):
            bin_path = nvidia_dir / "bin"
            if bin_path.exists():
                try:
                    os.add_dll_directory(str(bin_path))
                    os.environ["PATH"] = str(bin_path) + os.pathsep + os.environ.get("PATH", "")
                except Exception:
                    pass


_setup_cuda_environment()

# Cache de plantilla de mascara eliptica difusa (128x128)
_SOFT_ALPHA_128: Optional[np.ndarray] = None


def _get_soft_alpha_128() -> np.ndarray:
    global _SOFT_ALPHA_128
    if _SOFT_ALPHA_128 is None:
        size = 128
        center = (size // 2, size // 2)
        axes = (int(size * 0.44), int(size * 0.44))
        mask = np.zeros((size, size), dtype=np.uint8)
        cv2.ellipse(mask, center, axes, 0, 0, 360, 255, -1)
        mask = cv2.GaussianBlur(mask, (31, 31), 12)
        _SOFT_ALPHA_128 = mask
    return _SOFT_ALPHA_128


def _fast_paste_back(
    target_img: np.ndarray,
    bgr_fake: np.ndarray,
    M: np.ndarray,
    soft_alpha: np.ndarray,
    opacity: float = 1.0,
) -> np.ndarray:
    """Pega el rostro sintetizado usando la inversa afin restringida al bounding box de salida."""
    h, w = target_img.shape[:2]
    face_h, face_w = bgr_fake.shape[:2]
    IM = cv2.invertAffineTransform(M)

    corners = np.array(
        [[0, 0], [face_w, 0], [face_w, face_h], [0, face_h]], dtype=np.float32
    )
    transformed = (IM[:, :2] @ corners.T).T + IM[:, 2]
    x1 = int(np.floor(transformed[:, 0].min()))
    x2 = int(np.ceil(transformed[:, 0].max()))
    y1 = int(np.floor(transformed[:, 1].min()))
    y2 = int(np.ceil(transformed[:, 1].max()))
    if x1 >= x2 or y1 >= y2:
        return target_img

    pad = 2
    y1p, y2p = max(0, y1 - pad), min(h, y2 + pad + 1)
    x1p, x2p = max(0, x1 - pad), min(w, x2 + pad + 1)
    if y1p >= y2p or x1p >= x2p:
        return target_img

    IM_crop = IM.copy()
    IM_crop[0, 2] -= x1p
    IM_crop[1, 2] -= y1p
    crop_w, crop_h = x2p - x1p, y2p - y1p

    bgr_fake_crop = cv2.warpAffine(
        bgr_fake, IM_crop, (crop_w, crop_h), borderMode=cv2.BORDER_REPLICATE
    )
    alpha_crop = cv2.warpAffine(
        soft_alpha, IM_crop, (crop_w, crop_h), borderValue=0
    )

    if opacity < 0.99:
        alpha_crop = (alpha_crop.astype(np.float32) * opacity).astype(np.uint8)

    target_crop = target_img[y1p:y2p, x1p:x2p]
    alpha_3c = cv2.merge([alpha_crop, alpha_crop, alpha_crop])
    inv_alpha = 255 - alpha_3c

    # Fused SIMD uint8 blending via OpenCV
    a_fake = cv2.multiply(bgr_fake_crop, alpha_3c, scale=1.0 / 255.0)
    a_tgt = cv2.multiply(target_crop, inv_alpha, scale=1.0 / 255.0)
    target_img[y1p:y2p, x1p:x2p] = cv2.add(a_fake, a_tgt)
    return target_img


class FaceSwapEngine:
    """Motor desacoplado asincrono de intercambio facial para streaming a 60 FPS."""

    MAX_TARGET_JUMP = 2.0
    MAX_TARGET_SCALE = 1.5

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._det_app: Any = None
        self._swapper: Any = None
        self._target_embedding: Optional[np.ndarray] = None
        self._target_path: str = ""
        self._target_thumbnail_bgr: Optional[np.ndarray] = None
        self._is_loading = False
        self._load_error: Optional[str] = None
        self._last_inference_ms = 0.0

        # Asynchronous job queue and results
        self._jobs: queue.Queue = queue.Queue(maxsize=1)
        self._worker_lock = threading.Lock()
        self._latest_result: Optional[Tuple[str, np.ndarray]] = None
        self._generation = 0
        self._last_eyes: Optional[Tuple[np.ndarray, float]] = None
        self._det_count = 0
        self._cached_kps: Optional[np.ndarray] = None

        self._models_dir = Path.home() / ".insightface" / "models"
        self._swapper_path = self._models_dir / "inswapper_128.onnx"

        # Worker thread
        self._worker_thread = threading.Thread(
            target=self._async_worker_loop, name="DeepFaceAsyncWorker", daemon=True
        )
        self._worker_thread.start()

    @property
    def is_loading(self) -> bool:
        with self._lock:
            return self._is_loading

    @property
    def load_error(self) -> Optional[str]:
        with self._lock:
            return self._load_error

    @property
    def target_thumbnail(self) -> Optional[np.ndarray]:
        with self._lock:
            return self._target_thumbnail_bgr

    @property
    def last_inference_ms(self) -> float:
        with self._lock:
            return self._last_inference_ms

    def is_ready(self) -> bool:
        with self._lock:
            return (
                self._det_app is not None
                and self._swapper is not None
                and self._target_embedding is not None
            )

    def ensure_models_loaded(self) -> bool:
        with self._lock:
            if self._det_app is not None and self._swapper is not None:
                return True
            if self._is_loading:
                return False
            self._is_loading = True
            self._load_error = None

        def _loader():
            try:
                LOG.info("Cargando detector SCRFD y motor Inswapper en GPU CUDA...")
                import insightface

                providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]

                # Cargar detector ligero (solo modulo detection para no saturar con reconocimiento/edad)
                det_app = insightface.app.FaceAnalysis(
                    name="buffalo_l",
                    root=str(self._models_dir.parent),
                    allowed_modules=["detection"],
                    providers=providers,
                )
                det_app.prepare(ctx_id=0, det_size=(320, 320))

                # Cargar modelo Inswapper 128
                if not self._swapper_path.exists():
                    raise FileNotFoundError(
                        f"Modelo Inswapper no encontrado en {self._swapper_path}"
                    )

                swapper = insightface.model_zoo.get_model(
                    str(self._swapper_path),
                    download=False,
                    providers=providers,
                )

                with self._lock:
                    self._det_app = det_app
                    self._swapper = swapper
                    self._is_loading = False
                    self._load_error = None
                LOG.info("Modelos DeepFace IA cargados con exito en GPU.")

                if self._target_path:
                    self.set_target_face(self._target_path)

            except Exception as exc:
                LOG.exception("Error al inicializar modelos DeepFace IA: %s", exc)
                with self._lock:
                    self._is_loading = False
                    self._load_error = str(exc)

        threading.Thread(target=_loader, name="DeepFaceInitThread", daemon=True).start()
        return False

    def set_target_face(self, image_path: str) -> bool:
        if not image_path or not os.path.exists(image_path):
            with self._lock:
                self._target_embedding = None
                self._target_path = ""
                self._target_thumbnail_bgr = None
            return False

        with self._lock:
            self._target_path = image_path

        try:
            bgr = cv2.imread(image_path)
            if bgr is None:
                return False

            import insightface
            # Usar FaceAnalysis completo con reconocimiento solo para extraer el embedding de la foto origen una sola vez
            rec_app = insightface.app.FaceAnalysis(
                name="buffalo_l",
                root=str(self._models_dir.parent),
                allowed_modules=["detection", "recognition"],
                providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
            )
            rec_app.prepare(ctx_id=0, det_size=(640, 640))
            faces = rec_app.get(bgr)
            if not faces:
                LOG.warning("No se encontro rostro en la foto de referencia: %s", image_path)
                with self._lock:
                    self._target_embedding = None
                    self._target_thumbnail_bgr = None
                return False

            target = sorted(
                faces,
                key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]),
                reverse=True,
            )[0]

            embedding = target.normed_embedding

            # Miniatura
            x1, y1, x2, y2 = [int(v) for v in target.bbox]
            h, w = bgr.shape[:2]
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            side = int(max(x2 - x1, y2 - y1) * 1.3)
            nx1 = max(0, cx - side // 2)
            ny1 = max(0, cy - side // 2)
            nx2 = min(w, nx1 + side)
            ny2 = min(h, ny1 + side)
            thumb = bgr[ny1:ny2, nx1:nx2]
            if thumb.size > 0:
                thumb = cv2.resize(thumb, (96, 96), interpolation=cv2.INTER_AREA)

            with self._lock:
                self._target_embedding = embedding
                self._target_thumbnail_bgr = thumb
                self._generation += 1
            LOG.info("Embedding de rostro objetivo extraido satisfactoriamente.")
            return True

        except Exception as exc:
            LOG.exception("Error al procesar fotografia de identidad: %s", exc)
            return False

    def _async_worker_loop(self) -> None:
        """Hilo de fondo que ejecuta la inferencia Inswapper en GPU sin frenar la camara."""
        while True:
            try:
                job = self._jobs.get()
                if job is None:
                    break

                gen, swapper, embedding, aimg, grain_strength, target_path = job
                with self._lock:
                    if gen != self._generation:
                        continue

                t0 = time.perf_counter()

                # Preprocesar imagen alineada a tensor DNN
                blob = cv2.dnn.blobFromImage(
                    aimg,
                    1.0 / swapper.input_std,
                    swapper.input_size,
                    (swapper.input_mean,) * 3,
                    swapRB=True,
                )
                latent = embedding.reshape((1, -1))
                latent = np.dot(latent, swapper.emap)
                latent /= np.linalg.norm(latent)

                inputs = {swapper.input_names[0]: blob, swapper.input_names[1]: latent}
                pred = swapper.session.run(swapper.output_names, inputs)[0]
                fake = np.clip(255 * pred.transpose((0, 2, 3, 1))[0], 0, 255).astype(np.uint8)
                bgr_fake = np.ascontiguousarray(fake[:, :, ::-1])

                # Reinyeccion de textura y micro-poros en el espacio alineado 128x128 (< 0.2 ms)
                if grain_strength > 0.01:
                    orig_gray = cv2.cvtColor(aimg, cv2.COLOR_BGR2GRAY)
                    blurred = cv2.GaussianBlur(orig_gray, (0, 0), sigmaX=1.2)
                    high_pass = cv2.subtract(orig_gray, blurred)

                    swap_ycrcb = cv2.cvtColor(bgr_fake, cv2.COLOR_BGR2YCrCb)
                    y_chan, cr, cb = cv2.split(swap_ycrcb)
                    y_enhanced = cv2.addWeighted(
                        y_chan, 1.0, high_pass, float(grain_strength * 0.70), 0
                    )
                    bgr_fake = cv2.cvtColor(cv2.merge([y_enhanced, cr, cb]), cv2.COLOR_YCrCb2BGR)

                dt_ms = (time.perf_counter() - t0) * 1000.0

                with self._worker_lock:
                    self._latest_result = (target_path, bgr_fake)
                    self._last_inference_ms = round(dt_ms, 1)

            except Exception as exc:
                LOG.debug("Error en worker DeepFace: %s", exc)

    def swap_frame(self, frame_bgr: np.ndarray, cfg: dict[str, Any]) -> np.ndarray:
        """Paso critico síncrono ultra-rapido (<7 ms): alinea y pega con la transformacion actual."""
        if not self.is_ready():
            return frame_bgr

        with self._lock:
            det_app = self._det_app
            swapper = self._swapper
            embedding = self._target_embedding
            target_path = self._target_path
            gen = self._generation

        if det_app is None or swapper is None or embedding is None:
            return frame_bgr

        h, w = frame_bgr.shape[:2]

        try:
            from insightface.utils import face_align

            # 1. Deteccion de rostro optimizada en resolucion escalada (640w max)
            self._det_count += 1
            # Si ya tenemos un rostro y estamos entre cuadros, podemos usar tracking ligero cada 2 cuadros
            run_detection = (self._det_count % 2 == 0) or (self._cached_kps is None)

            if run_detection:
                if w > 640:
                    scale = 640.0 / w
                    det_w = 640
                    det_h = int(h * scale)
                    det_img = cv2.resize(frame_bgr, (det_w, det_h), interpolation=cv2.INTER_LINEAR)
                    bboxes, kpss = det_app.det_model.detect(det_img, max_num=1, metric="default")
                    if bboxes.shape[0] > 0:
                        kps = kpss[0] / scale
                        self._cached_kps = kps
                    else:
                        kps = self._cached_kps
                else:
                    bboxes, kpss = det_app.det_model.detect(frame_bgr, max_num=1, metric="default")
                    if bboxes.shape[0] > 0:
                        kps = kpss[0]
                        self._cached_kps = kps
                    else:
                        kps = self._cached_kps
            else:
                kps = self._cached_kps

            if kps is None:
                return frame_bgr

            # 2. Extraer recorte alineado 128x128 y matriz de similitud M del cuadro ACTUAL
            kps_f32 = np.asarray(kps, dtype=np.float32)
            aimg, M = face_align.norm_crop2(frame_bgr, kps_f32, 128)

            # 3. Enviar al hilo asincrono de GPU (si la cola esta llena, descarta cuadros viejos)
            grain_strength = float(cfg.get("faceswap_grain_reinject", 0.65))
            job = (gen, swapper, embedding, aimg, grain_strength, target_path)
            try:
                self._jobs.put_nowait(job)
            except queue.Full:
                try:
                    self._jobs.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._jobs.put_nowait(job)
                except queue.Full:
                    pass

            # 4. Obtener el ultimo resultado computado en GPU
            with self._worker_lock:
                res = self._latest_result

            if res is None or res[0] != target_path:
                return frame_bgr

            bgr_fake = res[1]

            # 5. Pegar con suavizado eliptico ultra-rapido (<2ms) en la posicion exacta del cuadro actual
            soft_alpha = _get_soft_alpha_128()
            similarity = float(cfg.get("faceswap_similarity", 0.85))
            swapped = _fast_paste_back(
                frame_bgr, bgr_fake, M, soft_alpha, opacity=similarity
            )
            return swapped

        except Exception as exc:
            LOG.debug("Fallo en swap_frame: %s", exc)
            return frame_bgr

    def release(self) -> None:
        with self._lock:
            self._det_app = None
            self._swapper = None
            self._target_embedding = None
            self._target_thumbnail_bgr = None
            self._cached_kps = None
            self._generation += 1
            with self._worker_lock:
                self._latest_result = None
