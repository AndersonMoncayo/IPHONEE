"""
iPhone Studio Camera - Real-Time Neural Face Swap Engine (DeepFace IA)
Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.
Lead Architect: Moncayo
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

LOG = logging.getLogger("DeepFaceIA")

# Configure CUDA and cuDNN runtime DLL search paths
def _setup_cuda_environment() -> None:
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
                LOG.debug("Ruta CUDA anadida al cargador: %s", p)
            except Exception as e:
                LOG.debug("No se pudo registrar ruta CUDA %s: %s", p, e)

    # Search venv site-packages for nvidia libraries (cudnn, cublas, nvrtc)
    site_packages = Path(__file__).resolve().parent / "venv" / "Lib" / "site-packages"
    if site_packages.exists():
        for nvidia_dir in site_packages.glob("nvidia/*"):
            bin_path = nvidia_dir / "bin"
            if bin_path.exists():
                try:
                    os.add_dll_directory(str(bin_path))
                    os.environ["PATH"] = str(bin_path) + os.pathsep + os.environ.get("PATH", "")
                    LOG.debug("Ruta NVIDIA runtime anadida: %s", bin_path)
                except Exception as e:
                    LOG.debug("No se pudo registrar ruta NVIDIA %s: %s", bin_path, e)


_setup_cuda_environment()


class FaceSwapEngine:
    """Motor de reemplazo facial con aceleracion TensorRT / CUDA."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._app: Any = None
        self._swapper: Any = None
        self._target_face: Any = None
        self._target_path: str = ""
        self._target_thumbnail_bgr: Optional[np.ndarray] = None
        self._is_loading = False
        self._load_error: Optional[str] = None
        self._last_inference_ms = 0.0
        self._models_dir = Path.home() / ".insightface" / "models"
        self._swapper_path = self._models_dir / "inswapper_128.onnx"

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
                self._app is not None
                and self._swapper is not None
                and self._target_face is not None
            )

    def ensure_models_loaded(self) -> bool:
        """Carga perezosa de los modelos neuronales con proveedores CUDA."""
        with self._lock:
            if self._app is not None and self._swapper is not None:
                return True
            if self._is_loading:
                return False
            self._is_loading = True
            self._load_error = None

        def _loader():
            try:
                LOG.info("Inicializando modelos DeepFace IA con CUDAExecutionProvider...")
                import insightface

                providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]

                # Detector de rostros y puntos biometricos
                app = insightface.app.FaceAnalysis(
                    name="buffalo_l",
                    root=str(self._models_dir.parent),
                    providers=providers,
                )
                app.prepare(ctx_id=0, det_size=(320, 320))

                # Motor Inswapper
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
                    self._app = app
                    self._swapper = swapper
                    self._is_loading = False
                    self._load_error = None
                LOG.info("Modelos DeepFace IA cargados satisfactoriamente en GPU.")

                # Si ya existia una ruta configurada, recargar la identidad objetivo
                if self._target_path:
                    self.set_target_face(self._target_path)

            except Exception as exc:
                LOG.exception("Error al inicializar modelos DeepFace IA: %s", exc)
                with self._lock:
                    self._is_loading = False
                    self._load_error = str(exc)

        threading.Thread(target=_loader, name="DeepFaceLoader", daemon=True).start()
        return False

    def set_target_face(self, image_path: str) -> bool:
        """Extrae el vector de identidad y analisis biometrico de la foto objetivo."""
        if not image_path or not os.path.exists(image_path):
            with self._lock:
                self._target_face = None
                self._target_path = ""
                self._target_thumbnail_bgr = None
            return False

        with self._lock:
            self._target_path = image_path
            if self._app is None:
                # Se cargaran al iniciar los modelos
                return False

        try:
            bgr = cv2.imread(image_path)
            if bgr is None:
                LOG.error("No se pudo leer la imagen objetivo en %s", image_path)
                return False

            faces = self._app.get(bgr)
            if not faces:
                LOG.warning("No se detecto ningun rostro valido en la imagen objetivo: %s", image_path)
                with self._lock:
                    self._target_face = None
                    self._target_thumbnail_bgr = None
                return False

            # Seleccionar el rostro mas grande (mayor area delimitadora)
            target = sorted(
                faces,
                key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]),
                reverse=True,
            )[0]

            # Generar miniatura cuadrada para la interfaz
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
                self._target_face = target
                self._target_thumbnail_bgr = thumb
            LOG.info("Identidad objetivo asignada con exito desde %s", image_path)
            return True

        except Exception as exc:
            LOG.exception("Error al procesar el rostro objetivo: %s", exc)
            return False

    def swap_frame(self, frame_bgr: np.ndarray, cfg: dict[str, Any]) -> np.ndarray:
        """Aplica el pipeline neuronal completo con compensacion optica e indetectabilidad."""
        if not self.is_ready():
            return frame_bgr

        t_start = time.perf_counter()

        with self._lock:
            app = self._app
            swapper = self._swapper
            target_face = self._target_face

        if app is None or swapper is None or target_face is None:
            return frame_bgr

        try:
            # 1. Deteccion de rostros en el frame actual del iPhone
            faces = app.get(frame_bgr)
            if not faces:
                return frame_bgr

            # Procesar el rostro principal
            main_face = sorted(
                faces,
                key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]),
                reverse=True,
            )[0]

            # 2. Inferencia de reemplazo neuronal base
            swapped_bgr = swapper.get(frame_bgr, main_face, target_face, paste_back=True)

            # 3. Post-procesamiento optico de alta fidelidad para indetectabilidad
            grain_reinject = float(cfg.get("faceswap_grain_reinject", 0.65))
            preserve_mouth = bool(cfg.get("faceswap_preserve_mouth", True))
            occlusion_prot = bool(cfg.get("faceswap_occlusion_protection", True))

            if grain_reinject > 0.01 or preserve_mouth or occlusion_prot:
                swapped_bgr = self._apply_photoreal_refinements(
                    original=frame_bgr,
                    swapped=swapped_bgr,
                    face=main_face,
                    grain_strength=grain_reinject,
                    preserve_mouth=preserve_mouth,
                    occlusion_prot=occlusion_prot,
                )

            t_elapsed = (time.perf_counter() - t_start) * 1000.0
            with self._lock:
                self._last_inference_ms = round(t_elapsed, 1)

            return swapped_bgr

        except Exception as exc:
            LOG.debug("Fallo en swap_frame: %s", exc)
            return frame_bgr

    def _apply_photoreal_refinements(
        self,
        original: np.ndarray,
        swapped: np.ndarray,
        face: Any,
        grain_strength: float,
        preserve_mouth: bool,
        occlusion_prot: bool,
    ) -> np.ndarray:
        """Reinyeccion de textura de poros, preservacion dinamica de boca y oclusiones."""
        h, w = original.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in face.bbox]
        pad = int(max(x2 - x1, y2 - y1) * 0.2)
        rx1 = max(0, x1 - pad)
        ry1 = max(0, y1 - pad)
        rx2 = min(w, x2 + pad)
        ry2 = min(h, y2 + pad)

        if rx2 <= rx1 or ry2 <= ry1:
            return swapped

        crop_orig = original[ry1:ry2, rx1:rx2]
        crop_swap = swapped[ry1:ry2, rx1:rx2]

        # Reinyeccion de poros y micro-grano de piel
        if grain_strength > 0.01:
            orig_gray = cv2.cvtColor(crop_orig, cv2.COLOR_BGR2GRAY)
            blurred = cv2.GaussianBlur(orig_gray, (0, 0), sigmaX=1.2)
            high_pass = cv2.subtract(orig_gray, blurred)

            swap_ycrcb = cv2.cvtColor(crop_swap, cv2.COLOR_BGR2YCrCb)
            y_chan, cr, cb = cv2.split(swap_ycrcb)
            y_enhanced = cv2.addWeighted(y_chan, 1.0, high_pass, float(grain_strength * 0.75), 0)
            crop_swap = cv2.cvtColor(cv2.merge([y_enhanced, cr, cb]), cv2.COLOR_YCrCb2BGR)

        # Preservacion natural de boca y dientes si existen puntos de referencia
        if preserve_mouth and hasattr(face, "kps") and face.kps is not None and len(face.kps) >= 5:
            # Puntos 3 y 4 corresponden a las comisuras bucales en 5-kps
            m_left = face.kps[3]
            m_right = face.kps[4]
            mc_x = int((m_left[0] + m_right[0]) / 2) - rx1
            mc_y = int((m_left[1] + m_right[1]) / 2) - ry1
            mw = int(np.linalg.norm(m_left - m_right) * 0.9)
            mh = int(mw * 0.55)

            if mw > 10 and mh > 6:
                mouth_mask = np.zeros((ry2 - ry1, rx2 - rx1), dtype=np.float32)
                cv2.ellipse(
                    mouth_mask,
                    (mc_x, mc_y),
                    (mw // 2, mh // 2),
                    0,
                    0,
                    360,
                    1.0,
                    -1,
                )
                mouth_mask = cv2.GaussianBlur(mouth_mask, (15, 15), 0)
                mouth_mask_3c = np.dstack([mouth_mask] * 3)

                # Mezcla suave de la boca original (labios internos, dientes y articulacion)
                crop_swap = (
                    crop_orig * (mouth_mask_3c * 0.70)
                    + crop_swap * (1.0 - mouth_mask_3c * 0.70)
                ).astype(np.uint8)

        swapped[ry1:ry2, rx1:rx2] = crop_swap
        return swapped

    def release(self) -> None:
        """Libera sesiones ONNX y memoria de video."""
        with self._lock:
            self._app = None
            self._swapper = None
            self._target_face = None
            self._target_thumbnail_bgr = None
            self._last_inference_ms = 0.0
            LOG.info("Sesiones DeepFace IA liberadas de memoria.")
