from __future__ import annotations

import atexit
import datetime
import logging
import queue
import threading
import time
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

import av
import numpy as np

LOG = logging.getLogger("iphone_cam")


class CinemaRecorder:
    """Non-blocking hardware-accelerated (NVENC) local cinema recorder using PyAV."""

    def __init__(self, recordings_dir: Path, max_queue: int = 48) -> None:
        self.recordings_dir = Path(recordings_dir)
        self.max_queue = max(8, int(max_queue))
        self._lock = threading.Lock()
        self._recording = False
        self._stop_event = threading.Event()
        self._video_q: queue.Queue[tuple[int, np.ndarray]] = queue.Queue(maxsize=self.max_queue)
        self._audio_q: queue.Queue[bytes] = queue.Queue(maxsize=240)
        self._worker: Optional[threading.Thread] = None

        self._output_path: Optional[Path] = None
        self._codec_requested: str = "hevc_nvenc"
        self._codec_used: str = ""
        self._container_fmt: str = "mkv"
        self._bitrate_mbps: int = 50
        self._width: int = 1920
        self._height: int = 1080
        self._fps: int = 60
        self._started_at: float = 0.0
        self._frames_written: int = 0
        self._frames_dropped: int = 0
        self._audio_samples: int = 0
        self._last_error: str = ""
        self._last_summary: dict[str, Any] = {}

        atexit.register(self._atexit_close)

    @property
    def is_recording(self) -> bool:
        return self._recording

    def _atexit_close(self) -> None:
        if self._recording:
            try:
                self.stop()
            except Exception:
                pass

    def _select_encoder_candidates(self, requested: str) -> list[tuple[str, dict[str, str], str]]:
        req = str(requested or "hevc_nvenc").lower().strip()
        br = str(int(self._bitrate_mbps) * 1_000_000)
        maxrate = str(int(self._bitrate_mbps * 1.25) * 1_000_000)
        bufsize = str(int(self._bitrate_mbps * 2) * 1_000_000)

        nvenc_hevc = (
            "hevc_nvenc",
            {
                "preset": "p5",
                "rc": "vbr",
                "cq": "16",
                "b:v": br,
                "maxrate": maxrate,
                "bufsize": bufsize,
                "g": str(self._fps),
                "bf": "0",
            },
            "yuv420p",
        )
        nvenc_h264 = (
            "h264_nvenc",
            {
                "preset": "p5",
                "rc": "vbr",
                "cq": "16",
                "b:v": br,
                "maxrate": maxrate,
                "bufsize": bufsize,
                "g": str(self._fps),
                "bf": "0",
            },
            "yuv420p",
        )
        sw_x264 = (
            "libx264",
            {
                "preset": "veryfast",
                "crf": "16",
                "g": str(self._fps),
                "bf": "0",
            },
            "yuv420p",
        )

        if req == "h264_nvenc":
            return [nvenc_h264, nvenc_hevc, sw_x264]
        if req == "libx264":
            return [sw_x264]
        return [nvenc_hevc, nvenc_h264, sw_x264]

    def _open_container(self, path: Path, container_fmt: str, codec_req: str) -> tuple[Any, Any, Optional[Any], str]:
        last_exc: Optional[Exception] = None
        fmt_name = "matroska" if container_fmt == "mkv" else "mp4"
        mux_opts: dict[str, str] = {}
        if fmt_name == "mp4":
            mux_opts = {"movflags": "frag_keyframe+empty_moov+default_base_moof"}

        for codec_name, opts, pix_fmt in self._select_encoder_candidates(codec_req):
            container = None
            try:
                container = av.open(str(path), mode="w", format=fmt_name, options=mux_opts)
                vstream = container.add_stream(codec_name, rate=self._fps)
                vstream.width = self._width
                vstream.height = self._height
                vstream.pix_fmt = pix_fmt
                vstream.bit_rate = int(self._bitrate_mbps) * 1_000_000
                vstream.time_base = Fraction(1, max(1, self._fps))
                vstream.options = opts

                # Color tagging (BT.709 for accurate playback across players/editors)
                try:
                    vstream.codec_context.color_primaries = 1
                    vstream.codec_context.color_trc = 1
                    vstream.codec_context.colorspace = 1
                except Exception:
                    pass

                astream = None
                try:
                    astream = container.add_stream("aac", rate=48000)
                    astream.layout = "stereo"
                    astream.bit_rate = 192000
                    astream.time_base = Fraction(1, 48000)
                except Exception as a_exc:
                    LOG.debug("Audio AAC track skipped in recorder: %s", a_exc)
                    astream = None

                # Force header/codec initialization with one sanity probe?
                # Open is delayed in PyAV until first encode/mux, so check codec context openability.
                vstream.codec_context.open()
                return container, vstream, astream, codec_name
            except Exception as exc:
                last_exc = exc
                if container is not None:
                    try:
                        container.close()
                    except Exception:
                        pass
                try:
                    if path.exists():
                        path.unlink()
                except OSError:
                    pass
                LOG.warning("Recorder encoder %s failed (%s); trying fallback", codec_name, exc)

        raise RuntimeError(f"No usable video encoder available for CinemaRecorder: {last_exc}")

    def start(
        self,
        width: int,
        height: int,
        fps: int,
        codec: str = "hevc_nvenc",
        bitrate_mbps: int = 50,
        container: str = "mkv",
    ) -> dict[str, Any]:
        with self._lock:
            if self._recording:
                return self._status_unlocked()

            self.recordings_dir.mkdir(parents=True, exist_ok=True)
            w = max(64, int(width) - (int(width) % 2))
            h = max(64, int(height) - (int(height) % 2))
            f = max(1, int(fps))
            br = max(10, min(150, int(bitrate_mbps)))
            cont = "mp4" if str(container).lower().strip() == "mp4" else "mkv"
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = self.recordings_dir / f"iPhoneCinema_{w}x{h}_{f}fps_{stamp}.{cont}"

            self._width = w
            self._height = h
            self._fps = f
            self._codec_requested = str(codec or "hevc_nvenc")
            self._bitrate_mbps = br
            self._container_fmt = cont
            self._output_path = out_path
            self._frames_written = 0
            self._frames_dropped = 0
            self._audio_samples = 0
            self._last_error = ""
            self._codec_used = ""
            self._stop_event.clear()

            while not self._video_q.empty():
                try:
                    self._video_q.get_nowait()
                except queue.Empty:
                    break
            while not self._audio_q.empty():
                try:
                    self._audio_q.get_nowait()
                except queue.Empty:
                    break

            try:
                container_obj, vstream, astream, codec_used = self._open_container(
                    out_path, cont, self._codec_requested
                )
            except Exception as exc:
                self._last_error = str(exc)
                self._recording = False
                return {"ok": False, "error": self._last_error, **self._status_unlocked()}

            self._codec_used = codec_used
            self._started_at = time.monotonic()
            self._recording = True

            self._worker = threading.Thread(
                target=self._writer_loop,
                args=(container_obj, vstream, astream, out_path),
                name="cinema-nvenc-writer",
                daemon=True,
            )
            self._worker.start()
            LOG.info(
                "CinemaRecorder iniciado: %s (%s %s Mbps %sx%s@%sfps)",
                out_path.name,
                codec_used,
                br,
                w,
                h,
                f,
            )
            return {"ok": True, **self._status_unlocked()}

    def submit_bgr(self, bgr: np.ndarray) -> None:
        if not self._recording:
            return
        if bgr.shape[1] != self._width or bgr.shape[0] != self._height:
            return
        # Copy so subsequent pipeline stages cannot mutate queued memory
        pts_ns = time.monotonic_ns()
        try:
            self._video_q.put_nowait((pts_ns, bgr.copy()))
        except queue.Full:
            self._frames_dropped += 1

    def submit_audio_pcm(self, pcm_bytes: bytes, sample_rate: int = 48000, channels: int = 2) -> None:
        if not self._recording or not pcm_bytes or sample_rate != 48000 or channels != 2:
            return
        try:
            self._audio_q.put_nowait(bytes(pcm_bytes))
        except queue.Full:
            pass

    def _writer_loop(self, container: Any, vstream: Any, astream: Optional[Any], out_path: Path) -> None:
        next_pts = 0
        audio_pts = 0
        mux_lock = threading.Lock()
        try:
            while not self._stop_event.is_set() or not self._video_q.empty():
                try:
                    _pts_ns, bgr = self._video_q.get(timeout=0.05)
                except queue.Empty:
                    bgr = None

                if bgr is not None:
                    vframe = av.VideoFrame.from_ndarray(bgr, format="bgr24")
                    vframe.pts = next_pts
                    vframe.time_base = Fraction(1, max(1, self._fps))
                    next_pts += 1
                    packets = vstream.encode(vframe)
                    with mux_lock:
                        for pkt in packets:
                            container.mux(pkt)
                    self._frames_written += 1

                if astream is not None:
                    for _ in range(8):
                        try:
                            pcm = self._audio_q.get_nowait()
                        except queue.Empty:
                            break
                        if len(pcm) < 4:
                            continue
                        usable = len(pcm) - (len(pcm) % 4)
                        samples = np.frombuffer(pcm[:usable], dtype=np.int16)
                        if samples.size == 0:
                            continue
                        packed = np.ascontiguousarray(samples.reshape(1, -1))
                        aframe = av.AudioFrame.from_ndarray(packed, format="s16", layout="stereo")
                        aframe.sample_rate = 48000
                        aframe.pts = audio_pts
                        aframe.time_base = Fraction(1, 48000)
                        audio_pts += packed.shape[1] // 2
                        self._audio_samples += packed.shape[1] // 2
                        for apkt in astream.encode(aframe):
                            with mux_lock:
                                container.mux(apkt)

            for pkt in vstream.encode(None):
                with mux_lock:
                    container.mux(pkt)
            if astream is not None:
                for apkt in astream.encode(None):
                    with mux_lock:
                        container.mux(apkt)
        except Exception as exc:
            self._last_error = str(exc)
            LOG.exception("CinemaRecorder writer error: %s", exc)
        finally:
            try:
                container.close()
            except Exception as close_exc:
                LOG.debug("CinemaRecorder close aviso: %s", close_exc)

            size_mb = 0.0
            try:
                if out_path.is_file():
                    size_mb = round(out_path.stat().st_size / (1024.0 * 1024.0), 2)
            except OSError:
                pass
            duration = round(max(0.0, time.monotonic() - self._started_at), 2) if self._started_at else 0.0
            with self._lock:
                self._last_summary = {
                    "path": str(out_path),
                    "filename": out_path.name,
                    "size_mb": size_mb,
                    "duration_s": duration,
                    "frames": self._frames_written,
                    "dropped": self._frames_dropped,
                    "codec_used": self._codec_used,
                    "bitrate_mbps": self._bitrate_mbps,
                    "error": self._last_error,
                }
                self._recording = False
            LOG.info(
                "CinemaRecorder finalizado: %s (%.2f MB, %s frames, %s drop, %.1fs, %s)",
                out_path.name,
                size_mb,
                self._frames_written,
                self._frames_dropped,
                duration,
                self._codec_used,
            )

    def stop(self) -> dict[str, Any]:
        worker: Optional[threading.Thread]
        with self._lock:
            if not self._recording:
                return {"ok": True, **self._status_unlocked(), "last": dict(self._last_summary)}
            self._stop_event.set()
            worker = self._worker

        if worker is not None:
            worker.join(timeout=8.0)

        with self._lock:
            self._worker = None
            return {"ok": True, **self._status_unlocked(), "last": dict(self._last_summary)}

    def _status_unlocked(self) -> dict[str, Any]:
        dur = round(max(0.0, time.monotonic() - self._started_at), 1) if self._recording and self._started_at else 0.0
        return {
            "recording": self._recording,
            "path": str(self._output_path) if self._output_path else "",
            "filename": self._output_path.name if self._output_path else "",
            "codec": self._codec_used or self._codec_requested,
            "bitrate_mbps": self._bitrate_mbps,
            "container": self._container_fmt,
            "duration_s": dur,
            "frames": self._frames_written,
            "dropped": self._frames_dropped,
            "error": self._last_error,
            "last": dict(self._last_summary),
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._status_unlocked()
