"""
ai_faceswap_v2.py - motor de face swap en vivo, version 2.

Misma API publica que ai_faceswap.FaceSwapEngine (is_ready, ensure_models_loaded,
set_target_face, swap_frame, release, ...) mas:
  - last_applied  (bool)  -> el llamador anula el JPEG si el cuadro fue modificado
  - telemetry     (Telemetry) y draw_osd_if_enabled(frame, cfg)

Cambios respecto a la v1 (todos con interruptor en config.json):
  1. Deteccion por ROI: SCRFD sobre un recorte alrededor de la cara anterior
     (landmarks mucho mas precisos) + deteccion completa cada N cuadros.
  2. KpsTracker: One-Euro sobre los 5 landmarks + vencimiento (TTL).
  3. faceswap_preserve_mouth      -> ahora SI conserva la boca real.
  4. faceswap_occlusion_protection-> ahora SI usa un ONNX de oclusion (XSeg).
  5. faceswap_color_match         -> transferencia LAB en el worker.
  6. Errores del worker visibles (warning limitado), no LOG.debug mudo.

NO probado con insightface/onnxruntime-gpu reales: solo con detector y swapper
simulados. Mida con el OSD antes de dejarlo en produccion.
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

from swap_quality import (ColorMatcher, aligned_template, FaceOccluder, KpsTracker, Telemetry, align_face,
                          build_face_alpha, build_mouth_keep, compose_alpha, draw_osd,
                          paste_back)

LOG = logging.getLogger("DeepFaceIA")


def _setup_cuda_environment() -> None:
    """Igual que la v1: DLLs de CUDA/cuDNN en Windows."""
    if os.name != "nt":
        return
    for p in (r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v13.2\bin\x64",
              r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v13.0\bin\x64",
              r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.6\bin\x64",
              r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.4\bin\x64"):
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


class FaceSwapEngine:
    """Motor asincrono: el hilo de camara alinea/pega, el worker infiere."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._det_app: Any = None
        self._swapper: Any = None
        self._occluder: Optional[FaceOccluder] = None
        self._occluder_path = ""
        self._occluder_loading = False
        self._target_embedding: Optional[np.ndarray] = None
        self._target_path = ""
        self._target_thumbnail_bgr: Optional[np.ndarray] = None
        self._is_loading = False
        self._load_error: Optional[str] = None
        self._last_inference_ms = 0.0
        self._size = 128

        self._jobs: queue.Queue = queue.Queue(maxsize=1)
        self._worker_lock = threading.Lock()
        self._latest: Optional[Tuple[str, np.ndarray, int]] = None
        self._result_id = 0
        self._generation = 0
        self._in_dtype = None

        self._tracker = KpsTracker()
        self._color = ColorMatcher()
        self._frame_n = 0
        self._alpha_cache: dict = {}
        self._mouth_cache: dict = {}
        self._warn_ts: dict = {}

        self.telemetry = Telemetry()
        self.last_applied = False

        self._models_dir = Path.home() / ".insightface" / "models"
        self._swapper_path = self._models_dir / "inswapper_128.onnx"

        self._worker_thread = threading.Thread(target=self._async_worker_loop,
                                               name="DeepFaceAsyncWorker", daemon=True)
        self._worker_thread.start()

    # ------------------------------------------------------------ propiedades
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
            return (self._det_app is not None and self._swapper is not None
                    and self._target_embedding is not None)

    # ----------------------------------------------------------------- utiles
    def _warn(self, key: str, msg: str, exc: Optional[BaseException] = None, every: float = 5.0) -> None:
        now = time.monotonic()
        if now - self._warn_ts.get(key, -1e9) >= every:
            self._warn_ts[key] = now
            LOG.warning("%s%s", msg, f": {exc!r}" if exc else "")

    def _face_alpha(self, size: int, taper: float = 0.06) -> np.ndarray:
        key = (size, round(taper, 4))
        if key not in self._alpha_cache:
            self._alpha_cache[key] = build_face_alpha(size, edge_taper=taper)
        return self._alpha_cache[key]

    def _mouth(self, size: int) -> np.ndarray:
        if size not in self._mouth_cache:
            self._mouth_cache[size] = build_mouth_keep(size)
        return self._mouth_cache[size]

    # ------------------------------------------------------------------ carga
    def ensure_models_loaded(self, cfg: Optional[dict] = None) -> bool:
        cfg = cfg or {}
        with self._lock:
            if self._det_app is not None and self._swapper is not None:
                return True
            if self._is_loading:
                return False
            self._is_loading = True
            self._load_error = None

        def _loader() -> None:
            try:
                import insightface

                providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
                swapper_providers: Any = providers
                if cfg.get("faceswap_trt") or os.environ.get("FACESWAP_TRT") == "1":
                    # EXPERIMENTAL: requiere el paquete `tensorrt` instalado.
                    cache = str(self._models_dir / "trt_cache")
                    os.makedirs(cache, exist_ok=True)
                    swapper_providers = [
                        ("TensorrtExecutionProvider", {"trt_fp16_enable": True,
                                                       "trt_engine_cache_enable": True,
                                                       "trt_engine_cache_path": cache}),
                        "CUDAExecutionProvider", "CPUExecutionProvider"]
                LOG.info("Cargando detector y swapper...")
                det_app = insightface.app.FaceAnalysis(
                    name="buffalo_l", root=str(self._models_dir.parent),
                    allowed_modules=["detection"], providers=providers)
                det_size = int(cfg.get("faceswap_det_size", 640))
                det_app.prepare(ctx_id=0, det_size=(det_size, det_size))

                path = Path(cfg.get("faceswap_swapper_path") or os.environ.get("FACESWAP_SWAPPER")
                            or self._swapper_path)
                if not path.exists():
                    raise FileNotFoundError(f"Modelo de swap no encontrado en {path}")
                swapper = insightface.model_zoo.get_model(str(path), download=False,
                                                          providers=swapper_providers)
                in_type = swapper.session.get_inputs()[0].type
                with self._lock:
                    self._det_app, self._swapper = det_app, swapper
                    self._size = int(swapper.input_size[0])
                    self._in_dtype = np.float16 if "float16" in in_type else np.float32
                    self._is_loading = False
                    self._load_error = None
                LOG.info("Modelos cargados (swap %s px, entrada %s).", self._size, in_type)
                if self._target_path:
                    self.set_target_face(self._target_path)
            except Exception as exc:
                LOG.exception("Error al inicializar modelos: %s", exc)
                with self._lock:
                    self._is_loading = False
                    self._load_error = str(exc)

        threading.Thread(target=_loader, name="DeepFaceInitThread", daemon=True).start()
        return False

    def _ensure_occluder(self, path: str) -> None:
        """Carga el ocluder en segundo plano la primera vez que se pide."""
        with self._lock:
            if self._occluder_loading or (self._occluder is not None and self._occluder_path == path):
                return
            self._occluder_loading = True

        def _load() -> None:
            try:
                providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
                occ = FaceOccluder(path, providers=providers)
                with self._lock:
                    self._occluder, self._occluder_path = occ, path
                LOG.info("Ocluder cargado: %s (%d px, %s)", path, occ.size,
                         "NHWC" if occ.nhwc else "NCHW")
            except Exception as exc:
                self._warn("occluder_load", f"No se pudo cargar el ocluder {path}", exc, every=30)
            finally:
                with self._lock:
                    self._occluder_loading = False

        threading.Thread(target=_load, name="OccluderInit", daemon=True).start()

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

            rec_app = insightface.app.FaceAnalysis(
                name="buffalo_l", root=str(self._models_dir.parent),
                allowed_modules=["detection", "recognition"],
                providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
            rec_app.prepare(ctx_id=0, det_size=(640, 640))
            faces = rec_app.get(bgr)
            if not faces:
                LOG.warning("No se encontro rostro en la foto de referencia: %s", image_path)
                with self._lock:
                    self._target_embedding = None
                    self._target_thumbnail_bgr = None
                return False
            target = sorted(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]),
                            reverse=True)[0]
            x1, y1, x2, y2 = [int(v) for v in target.bbox]
            h, w = bgr.shape[:2]
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            side = int(max(x2 - x1, y2 - y1) * 1.3)
            nx1, ny1 = max(0, cx - side // 2), max(0, cy - side // 2)
            thumb = bgr[ny1:min(h, ny1 + side), nx1:min(w, nx1 + side)]
            if thumb.size > 0:
                thumb = cv2.resize(thumb, (96, 96), interpolation=cv2.INTER_AREA)
            with self._lock:
                self._target_embedding = target.normed_embedding
                self._target_thumbnail_bgr = thumb
                self._generation += 1
                self._color.reset()
            LOG.info("Embedding de rostro objetivo extraido.")
            return True
        except Exception as exc:
            LOG.exception("Error al procesar fotografia de identidad: %s", exc)
            return False

    # ----------------------------------------------------------------- worker
    def _async_worker_loop(self) -> None:
        while True:
            try:
                job = self._jobs.get()
                if job is None:
                    break
                with self._lock:
                    if job["gen"] != self._generation:
                        continue
                swapper = job["swapper"]
                aimg = job["aimg"]
                t0 = time.perf_counter()

                blob = cv2.dnn.blobFromImage(aimg, 1.0 / swapper.input_std, swapper.input_size,
                                             (swapper.input_mean,) * 3, swapRB=True)
                latent = job["embedding"].reshape((1, -1))
                latent = np.dot(latent, swapper.emap)
                latent /= np.linalg.norm(latent)
                if self._in_dtype is np.float16:
                    blob, latent = blob.astype(np.float16), latent.astype(np.float16)
                inputs = {swapper.input_names[0]: blob, swapper.input_names[1]: latent}
                pred = swapper.session.run(swapper.output_names, inputs)[0]
                fake = np.clip(255 * pred.astype(np.float32).transpose((0, 2, 3, 1))[0], 0, 255).astype(np.uint8)
                bgr_fake = np.ascontiguousarray(fake[:, :, ::-1])

                grain = job["grain"]
                if grain > 0.01:
                    orig_gray = cv2.cvtColor(aimg, cv2.COLOR_BGR2GRAY)
                    high_pass = cv2.subtract(orig_gray, cv2.GaussianBlur(orig_gray, (0, 0), sigmaX=1.2))
                    y, cr, cb = cv2.split(cv2.cvtColor(bgr_fake, cv2.COLOR_BGR2YCrCb))
                    y = cv2.addWeighted(y, 1.0, high_pass, float(grain * 0.70), 0)
                    bgr_fake = cv2.cvtColor(cv2.merge([y, cr, cb]), cv2.COLOR_YCrCb2BGR)

                if job["color"]:
                    self._color.strength = job["color_strength"]
                    bgr_fake = self._color.apply(bgr_fake, aimg, job["weight"])

                dt_ms = (time.perf_counter() - t0) * 1000.0
                with self._worker_lock:
                    self._result_id += 1
                    self._latest = (job["path"], bgr_fake, self._result_id)
                    self._last_inference_ms = round(dt_ms, 1)
                self.telemetry.stage("swap", dt_ms)
            except Exception as exc:
                self._warn("worker", "Fallo en el worker de swap", exc)

    # -------------------------------------------------------------- deteccion
    @staticmethod
    def _run_det(det_app: Any, img: np.ndarray, size: int) -> Optional[np.ndarray]:
        model = det_app.det_model
        try:
            bboxes, kpss = model.detect(img, input_size=(size, size), max_num=1, metric="default")
        except TypeError:
            model.input_size = (size, size)
            bboxes, kpss = model.detect(img, max_num=1, metric="default")
        if bboxes is None or bboxes.shape[0] == 0 or kpss is None:
            return None
        return np.asarray(kpss[0], dtype=np.float32)

    def _detect(self, det_app: Any, frame: np.ndarray, cfg: dict) -> Optional[np.ndarray]:
        h, w = frame.shape[:2]
        det_size = int(cfg.get("faceswap_det_size", 640))
        roi_size = int(cfg.get("faceswap_roi_size", 320))
        full_every = max(1, int(cfg.get("faceswap_full_every", 60)))
        prev = self._tracker.kps
        if cfg.get("faceswap_roi_detect", True) and prev is not None and self._frame_n % full_every:
            half = max(self._tracker.face_scale(prev) * 3.2, 64.0)
            cx, cy = prev.mean(axis=0)
            x1, y1 = int(max(0, cx - half)), int(max(0, cy - half))
            x2, y2 = int(min(w, cx + half)), int(min(h, cy + half))
            if x2 - x1 >= 32 and y2 - y1 >= 32:
                kps = self._run_det(det_app, frame[y1:y2, x1:x2], roi_size)
                if kps is not None:
                    return kps + np.array([x1, y1], dtype=np.float32)
        scale = det_size / float(max(h, w))
        img = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) \
            if scale < 1.0 else frame
        kps = self._run_det(det_app, img, det_size)
        return None if kps is None else kps / min(scale, 1.0)

    # --------------------------------------------------------------- camino critico
    def swap_frame(self, frame_bgr: np.ndarray, cfg: dict) -> np.ndarray:
        self.last_applied = False
        if not self.is_ready():
            return frame_bgr
        with self._lock:
            det_app, swapper = self._det_app, self._swapper
            embedding, target_path = self._target_embedding, self._target_path
            gen, size = self._generation, self._size
        if det_app is None or swapper is None or embedding is None:
            return frame_bgr

        t_frame = time.monotonic()
        self._frame_n += 1
        self._tracker.configure(ttl_frames=cfg.get("faceswap_ttl_frames", 6),
                                min_cutoff=cfg.get("faceswap_smooth_min_cutoff", 1.5),
                                beta=cfg.get("faceswap_smooth_beta", 15.0),
                                smooth=cfg.get("faceswap_smooth", True))
        try:
            t0 = time.perf_counter()
            kps_raw = self._detect(det_app, frame_bgr, cfg)
            t1 = time.perf_counter()
            kps = self._tracker.update(kps_raw, t_frame)
            if kps is None:
                self.telemetry.frame(t_frame, None)
                return frame_bgr

            aimg, m = align_face(frame_bgr, kps, size)
            tpl = aligned_template(size)
            ioc = self._tracker.face_scale(kps)
            self.telemetry.gauge("ioc_px", ioc)
            self.telemetry.gauge("upscale", ioc / float(np.linalg.norm(tpl[1] - tpl[0])))

            # Proteccion de perfil / angulo extremo: atenuacion progresiva si yaw > 45 deg
            eye_l, eye_r, nose = kps[0], kps[1], kps[2]
            eye_dist = float(np.linalg.norm(eye_r - eye_l))
            yaw_opacity = 1.0
            if eye_dist > 1.0:
                eye_vec = (eye_r - eye_l) / eye_dist
                t_proj = float(np.dot(nose - eye_l, eye_vec)) / eye_dist
                yaw_factor = abs(t_proj - 0.5) * 2.0  # 0.0 frontal, 1.0 perfil total
                if yaw_factor > 0.55:
                    yaw_opacity = max(0.0, min(1.0, (0.75 - yaw_factor) / 0.20))

            occl = None
            occ_path = cfg.get("faceswap_occluder_path", "")
            if cfg.get("faceswap_occlusion_protection", False) and occ_path:
                self._ensure_occluder(occ_path)
                with self._lock:
                    occ = self._occluder
                if occ is not None:
                    occ_crop = aimg if occ.size == size else align_face(frame_bgr, kps, occ.size)[0]
                    occl = occ.keep_mask(occ_crop)
                    if occl.shape[0] != size:
                        occl = cv2.resize(occl, (size, size), interpolation=cv2.INTER_AREA)

            mouth = None
            if cfg.get("faceswap_preserve_mouth", False):
                kps_aligned = cv2.transform(kps.reshape(1, 5, 2), m)[0]
                mouth = build_mouth_keep(size, mouth_kps=kps_aligned[3:5])

            alpha = compose_alpha(self._face_alpha(size, float(cfg.get("faceswap_edge_taper", 0.06))), mouth, occl,
                                  float(cfg.get("faceswap_mouth_strength", 0.9)))
            t2 = time.perf_counter()

            job = {"gen": gen, "swapper": swapper, "embedding": embedding, "aimg": aimg,
                   "weight": alpha, "grain": float(cfg.get("faceswap_grain_reinject", 0.0)),
                   "path": target_path, "color": bool(cfg.get("faceswap_color_match", True)),
                   "color_strength": float(cfg.get("faceswap_color_strength", 0.9))}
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

            with self._worker_lock:
                res = self._latest
            if res is None or res[0] != target_path:
                self.telemetry.frame(t_frame, None)
                return frame_bgr
            _, bgr_fake, rid = res

            interp = cv2.INTER_CUBIC if cfg.get("faceswap_interp", "linear") == "cubic" else cv2.INTER_LINEAR
            effective_opacity = float(cfg.get("faceswap_similarity", 1.0)) * yaw_opacity
            out = paste_back(frame_bgr, bgr_fake, m, alpha,
                             opacity=effective_opacity, interp=interp)
            t3 = time.perf_counter()
            self.telemetry.stage("detect", (t1 - t0) * 1000.0)
            self.telemetry.stage("mask", (t2 - t1) * 1000.0)
            self.telemetry.stage("paste", (t3 - t2) * 1000.0)
            self.telemetry.frame(t_frame, rid)
            self.last_applied = True
            return out
        except Exception as exc:
            self._warn("swap_frame", "Fallo en swap_frame", exc)
            return frame_bgr

    def draw_osd_if_enabled(self, frame_bgr: np.ndarray, cfg: dict) -> np.ndarray:
        if cfg.get("debug_osd"):
            draw_osd(frame_bgr, self.telemetry.osd_text())
        return frame_bgr

    def release(self) -> None:
        with self._lock:
            self._det_app = None
            self._swapper = None
            self._occluder = None
            self._target_embedding = None
            self._target_thumbnail_bgr = None
            self._tracker.reset()
            self._color.reset()
            self._generation += 1
            with self._worker_lock:
                self._latest = None
