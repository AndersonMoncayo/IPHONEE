from __future__ import annotations

import argparse
import asyncio
import ctypes
import datetime
import html
import io
import ipaddress
import logging
import mmap
import os
import signal
import socket
import struct
import sys
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional

PROCESS_START_PERF = time.perf_counter()

import av
import cv2
import numpy as np
import segno
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import AlreadyMountedError, ConnectionTerminatedError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.diagnostics import DiagnosticsService
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.process_control import ProcessControl
from pymobiledevice3.services.installation_proxy import InstallationProxyService
from pymobiledevice3.services.mobile_image_mounter import DeveloperDiskImageMounter, auto_mount
from pymobiledevice3.services.notification_proxy import NotificationProxyService
from pymobiledevice3.services.screenshot import ScreenshotService
from PIL import Image
from pymobiledevice3.services.power_assertion import PowerAssertionService

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from cinema_pipeline import (
    CinemaColorEngine,
    apply_cinema_scopes,
    ensure_default_luts,
    list_available_luts,
)
from cinema_recorder import CinemaRecorder
from config_store import (
    CONFIG_PATH,
    DEFAULT_CONFIG,
    LOOK_PRESETS,
    RESOLUTION_PRESETS,
    OpticalImageProcessor,
    load_config,
    save_config,
)
from studio_ui import run_studio_gui

ROOT_DIR = ENGINE_DIR.parent
CERT_DIR = ENGINE_DIR / "certs"
CAPTURES_DIR = ROOT_DIR / "captures"
LOG_DIR = ROOT_DIR / "logs"
WORKER_PID_FILE = LOG_DIR / "worker.pid"
TEARDOWN_DONE_FILE = LOG_DIR / "teardown.done"

OBS_SHM_NAME = "OBSVirtualCamVideo"
OBS_SHM_STATE_READY = 2
OBS_SHM_STATE_STOPPING = 3
OBS_SHM_HEADER_SIZE = 0x40
OBS_SLOT_HEADER_SIZE = 0x20

IRIUN_SHM_NAME = r"Global\242C35CFE1974E5AB3C65625F6B417DD"
IRIUN_EVENT_NAME = r"Global\86A5E7A53B494A4AB6DFCF3422E84227"
IRIUN_SHM_SIZE = 0x02F8E180

USB_CAM_BUNDLE_CANDIDATES = ("com.studio.iphonestudiocam", "iriun.usb.webcam")
USB_CAM_PORTS = (4699, 4697)

CMD_KEEPALIVE_PING = 0x03000004
CMD_KEEPALIVE_PONG = 0x04000004
CMD_CLOCK_SYNC = 0x09000010
CMD_SET_FORMAT = 0x0B000018
CMD_CLIENT_INFO = 0x1100000C
CMD_BUTTON_EVENT = 0x1000000C
CMD_FOCUS_TAP = 0x12000010
CMD_FOCUS_DIST = 0x1900000C
CMD_ACTIVE_CFG = 0x1A000010

ACTION_FLASH_TORCH = 2
ACTION_FLIP_CAMERA = 3
ACTION_ZOOM = 4
ACTION_FOCUS_LOCK = 5
ACTION_ISO = 6
ACTION_EXPOSURE_TIME = 7
ACTION_EXPOSURE_BIAS = 8
ACTION_WHITE_BALANCE = 9
ACTION_MIC_TOGGLE = 10
ACTION_CLOSE_APP = 11
ACTION_ENABLE_FOCUS = 12
ACTION_BATTERY_REPORT = 13
ACTION_CAMERA_LENS = 14

OPCODE_INFO = 0x01
OPCODE_DISCONNECT = 0x02
OPCODE_PING = 0x03
OPCODE_AUDIO = 0x07
OPCODE_VIDEO = 0x08
OPCODE_CLOCK = 0x09
OPCODE_CAPS = 0x0A
OPCODE_KEEPALIVE_INTERVAL = 2.0

def configure_logging() -> logging.Logger:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("iphone_cam")
    log.setLevel(logging.INFO)
    if not log.handlers:
        fh = RotatingFileHandler(LOG_DIR / "session.log", maxBytes=1_500_000, backupCount=2, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        log.addHandler(fh)
        if sys.stderr is not None and not os.environ.get("IPHONE_CAM_LOG_NO_STDERR"):
            sh = logging.StreamHandler(sys.stderr)
            sh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            log.addHandler(sh)
    return log

LOG = configure_logging()

def get_lan_ipv4_addresses() -> list[str]:
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                found.add(ip)
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 80))
            ip = s.getsockname()[0]
            if not ip.startswith("127."):
                found.add(ip)
    except OSError:
        pass
    return sorted(found, key=lambda ip: (0 if ip.startswith("192.168.") else 1, ip))

def ensure_tls_certificates(cert_dir: Path, san_ips: list[str]) -> tuple[Path, Path, Path]:
    cert_dir.mkdir(parents=True, exist_ok=True)
    ca_key_path = cert_dir / "iphone_local_ca.key"
    ca_crt_path = cert_dir / "iphone_local_ca.cer"
    srv_key_path = cert_dir / "iphone_server.key"
    srv_crt_path = cert_dir / "iphone_server.crt"
    san_meta_path = cert_dir / "san_ips.txt"

    desired_ips = sorted({"127.0.0.1", *san_ips})
    san_signature = ",".join(desired_ips)
    now = datetime.datetime.now(datetime.timezone.utc)

    if not (ca_key_path.exists() and ca_crt_path.exists()):
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        ca_name = x509.Name(
            [
                x509.NameAttribute(NameOID.COMMON_NAME, "iPhone Direct Camera Local CA"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Desktop iPhone Workstation"),
            ]
        )
        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1825))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(ca_key, hashes.SHA256())
        )
        ca_key_path.write_bytes(
            ca_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        ca_crt_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    else:
        ca_key = serialization.load_pem_private_key(ca_key_path.read_bytes(), password=None)
        ca_cert = x509.load_pem_x509_certificate(ca_crt_path.read_bytes())

    need_leaf = not (
        srv_key_path.exists()
        and srv_crt_path.exists()
        and san_meta_path.exists()
        and san_meta_path.read_text(encoding="utf-8").strip() == san_signature
    )
    if need_leaf:
        srv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        srv_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, desired_ips[-1])])
        san_entries: list[x509.GeneralName] = [x509.DNSName("localhost")]
        for ip_str in desired_ips:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
        srv_cert = (
            x509.CertificateBuilder()
            .subject_name(srv_name)
            .issuer_name(ca_cert.subject)
            .public_key(srv_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=825))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .sign(ca_key, hashes.SHA256())
        )
        srv_key_path.write_bytes(
            srv_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        srv_crt_path.write_bytes(srv_cert.public_bytes(serialization.Encoding.PEM))
        san_meta_path.write_text(san_signature, encoding="utf-8")

    return srv_crt_path, srv_key_path, ca_crt_path

def render_qr_bgr(url: str, target_px: int = 240) -> np.ndarray:
    qr = segno.make(url, error="M")
    mat = np.array(qr.matrix, dtype=np.uint8)
    border = 4
    padded = np.zeros((mat.shape[0] + 2 * border, mat.shape[1] + 2 * border), dtype=np.uint8)
    padded[border:-border, border:-border] = mat
    gray = np.where(padded > 0, np.uint8(0), np.uint8(255))
    scaled = cv2.resize(gray, (target_px, target_px), interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(scaled, cv2.COLOR_GRAY2BGR)

def build_waiting_bgr(
    width: int,
    height: int,
    headline: str,
    detail: str,
    qr_url: Optional[str] = None,
    qr_tile: Optional[np.ndarray] = None,
) -> np.ndarray:
    canvas = np.full((height, width, 3), 16, dtype=np.uint8)
    pad_x = max(56, width // 16)
    top_y = max(140, height // 3)
    scale_h = max(0.85, width / 1150.0)
    scale_d = max(0.55, width / 1750.0)

    cv2.putText(canvas, headline, (pad_x, top_y), cv2.FONT_HERSHEY_SIMPLEX, scale_h, (242, 245, 250), 2, cv2.LINE_AA)
    cv2.putText(canvas, detail, (pad_x, top_y + int(58 * scale_h)), cv2.FONT_HERSHEY_SIMPLEX, scale_d, (165, 200, 230), 2, cv2.LINE_AA)
    cv2.putText(
        canvas,
        f"OBS Stream: http://127.0.0.1:8788/stream.mjpg  |  VirtualCam: {width}x{height}",
        (pad_x, top_y + int(112 * scale_h)),
        cv2.FONT_HERSHEY_SIMPLEX,
        scale_d * 0.9,
        (135, 165, 190),
        1,
        cv2.LINE_AA,
    )

    if qr_url:
        tile = qr_tile if qr_tile is not None else render_qr_bgr(qr_url, max(180, min(320, height // 3)))
        th, tw = tile.shape[:2]
        qx = max(pad_x, width - tw - pad_x)
        qy = max(48, (height - th) // 2)
        if qx > pad_x + 40 and qy + th + 40 < height:
            canvas[qy : qy + th, qx : qx + tw] = tile
            cv2.putText(
                canvas,
                "Sin app USB? Escanea con Camara iOS:",
                (qx - 10, qy - 16),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (190, 225, 250),
                1,
                cv2.LINE_AA,
            )
            cv2.putText(
                canvas,
                qr_url,
                (qx - 10, qy + th + 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.52,
                (125, 211, 252),
                1,
                cv2.LINE_AA,
            )
    return canvas

_NV12_REUSABLE_BUF: Optional[np.ndarray] = None
_NV12_BUF_SHAPE: tuple[int, int] = (0, 0)
_NV12_BUF_LOCK = threading.Lock()

def fast_bgr_to_nv12_memory(bgr: np.ndarray, width: int, height: int) -> np.ndarray:
    global _NV12_REUSABLE_BUF, _NV12_BUF_SHAPE
    if bgr.shape[1] != width or bgr.shape[0] != height:
        interp = cv2.INTER_AREA if (width < bgr.shape[1] or height < bgr.shape[0]) else cv2.INTER_LINEAR
        bgr = cv2.resize(bgr, (width, height), interpolation=interp)

    y_size = width * height
    frame_bytes = y_size * 3 // 2

    with _NV12_BUF_LOCK:
        if _NV12_REUSABLE_BUF is None or _NV12_BUF_SHAPE != (width, height):
            _NV12_REUSABLE_BUF = np.empty(frame_bytes, dtype=np.uint8)
            _NV12_BUF_SHAPE = (width, height)
        out_buf = _NV12_REUSABLE_BUF

    i420 = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420)
    uv_h = height // 2
    uv_w = width // 2

    out_buf[:y_size] = i420[:height, :].reshape(-1)
    u = i420[height : height + uv_h // 2, :].reshape(uv_h, uv_w)
    v = i420[height + uv_h // 2 :, :].reshape(uv_h, uv_w)
    uv_interleaved = cv2.merge([u, v]).reshape(-1)
    out_buf[y_size:] = uv_interleaved

    return out_buf

def bgr_to_nv12_bytes(bgr: np.ndarray, width: int, height: int) -> bytes:
    arr = fast_bgr_to_nv12_memory(bgr, width, height)
    return arr.tobytes()

def is_optical_identity(cfg: dict[str, Any], frame_w: int, frame_h: int) -> bool:
    if cfg.get("faceswap_enabled", False):
        return False
    tw = int(cfg.get("width", 1920))
    th = int(cfg.get("height", 1080))
    if tw != frame_w or th != frame_h:
        return False
    if cfg.get("blank", False):
        return False
    if cfg.get("mirror", False):
        return False
    if int(cfg.get("rotation", 0)) % 360 != 0:
        return False
    if abs(float(cfg.get("exposure_ev", 0.0))) > 0.01:
        return False
    if int(cfg.get("brightness", 0)) != 0:
        return False
    if abs(float(cfg.get("contrast", 1.0)) - 1.0) > 0.01:
        return False
    if abs(float(cfg.get("gain", 1.0)) - 1.0) > 0.01:
        return False
    if abs(float(cfg.get("gamma", 1.0)) - 1.0) > 0.01:
        return False
    if abs(float(cfg.get("saturation", 1.0)) - 1.0) > 0.01:
        return False
    if int(cfg.get("temperature", 0)) != 0:
        return False
    if float(cfg.get("sharpness", 0.0)) > 0.01:
        return False
    if float(cfg.get("clarity", 0.0)) > 0.01:
        return False
    if CinemaColorEngine.is_active(cfg):
        return False
    return True

class ObsVirtualCamSink:

    def __init__(self, width: int, height: int, fps: int = 30) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._closed = False
        self._mm: Optional[mmap.mmap] = None
        self._idx = 0
        self._last_push_time = time.monotonic()
        self._latest_nv12: Optional[bytes] = None
        self.configure(width, height, fps)
        self._thread = threading.Thread(target=self._watchdog_pump_loop, name="obs-vcam-pump", daemon=True)
        self._thread.start()

    def configure(self, width: int, height: int, fps: int = 30) -> None:
        if width % 2 or height % 2:
            raise ValueError("Width and height must be even for NV12.")
        new_fps = max(1, fps)
        with self._lock:
            if not self._closed and self._mm is not None and width == self.width and height == self.height:
                self.fps = new_fps
                self.interval_100ns = int(10_000_000 // new_fps)
                struct.pack_into("<Q", self._mm, struct.calcsize("<IIIIIIIiiI"), self.interval_100ns)
                return

        waiting_nv12 = bgr_to_nv12_bytes(
            build_waiting_bgr(width, height, f"iPhone Direct Camera ({width}x{height})", "Conectando con el iPhone..."),
            width,
            height,
        )
        with self._lock:
            if self._mm is not None:
                try:
                    struct.pack_into("<I", self._mm, 8, OBS_SHM_STATE_STOPPING)
                except Exception:
                    pass
                try:
                    self._mm.close()
                except Exception:
                    pass
                time.sleep(0.02)

            self.width = width
            self.height = height
            self.fps = new_fps
            self.interval_100ns = int(10_000_000 // self.fps)
            self.frame_bytes = width * height * 3 // 2
            self.slot_stride = (OBS_SLOT_HEADER_SIZE + self.frame_bytes + 31) & ~31
            self.offsets = [OBS_SHM_HEADER_SIZE + i * self.slot_stride for i in range(3)]
            self.total_size = OBS_SHM_HEADER_SIZE + 3 * self.slot_stride
            self._idx = 0

            self._mm = mmap.mmap(-1, self.total_size, tagname=OBS_SHM_NAME)
            struct.pack_into(
                "<IIIIIIIiiIQ",
                self._mm,
                0,
                0,
                0,
                OBS_SHM_STATE_READY,
                self.offsets[0],
                self.offsets[1],
                self.offsets[2],
                0,
                self.width,
                self.height,
                0,
                self.interval_100ns,
            )
            self._latest_nv12 = waiting_nv12
            self._last_push_time = time.monotonic()

    def push_nv12_planes(self, y_plane: Any, uv_plane: Any) -> None:
        with self._lock:
            if self._closed or self._mm is None:
                return
            mm = self._mm
            slot = self.offsets[self._idx % 3]
            ts_100ns = time.monotonic_ns() // 100
            struct.pack_into("<Q", mm, slot, ts_100ns)

            dest = slot + OBS_SLOT_HEADER_SIZE
            y_len = self.width * self.height
            uv_len = y_len // 2

            mm[dest : dest + y_len] = y_plane
            mm[dest + y_len : dest + y_len + uv_len] = uv_plane

            struct.pack_into("<II", mm, 0, self._idx, self._idx)
            self._idx += 1
            self._last_push_time = time.monotonic()

    def push_bgr(self, bgr: np.ndarray) -> None:
        with self._lock:
            tw, th = self.width, self.height
        nv12_arr = fast_bgr_to_nv12_memory(bgr, tw, th)
        with self._lock:
            if self._closed or self._mm is None:
                return
            slot = self.offsets[self._idx % 3]
            ts_100ns = time.monotonic_ns() // 100
            struct.pack_into("<Q", self._mm, slot, ts_100ns)
            dest = slot + OBS_SLOT_HEADER_SIZE
            self._mm[dest : dest + self.frame_bytes] = nv12_arr
            struct.pack_into("<II", self._mm, 0, self._idx, self._idx)
            self._idx += 1
            self._last_push_time = time.monotonic()

    def push_nv12(self, nv12: bytes) -> None:
        with self._lock:
            if self._closed or self._mm is None:
                return
            if len(nv12) == self.frame_bytes:
                self._latest_nv12 = nv12
                slot = self.offsets[self._idx % 3]
                ts_100ns = time.monotonic_ns() // 100
                struct.pack_into("<Q", self._mm, slot, ts_100ns)
                dest = slot + OBS_SLOT_HEADER_SIZE
                self._mm[dest : dest + self.frame_bytes] = nv12
                struct.pack_into("<II", self._mm, 0, self._idx, self._idx)
                self._idx += 1
                self._last_push_time = time.monotonic()

    def _watchdog_pump_loop(self) -> None:
        while not self._stop_event.is_set():
            time.sleep(0.030)
            now = time.monotonic()
            with self._lock:
                if self._closed or self._mm is None:
                    continue
                if (now - self._last_push_time) > 0.100 and self._latest_nv12 is not None:
                    slot = self.offsets[self._idx % 3]
                    ts_100ns = time.monotonic_ns() // 100
                    struct.pack_into("<Q", self._mm, slot, ts_100ns)
                    dest = slot + OBS_SLOT_HEADER_SIZE
                    self._mm[dest : dest + self.frame_bytes] = self._latest_nv12
                    struct.pack_into("<II", self._mm, 0, self._idx, self._idx)
                    self._idx += 1
                    self._last_push_time = now

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_event.set()
        self._thread.join(timeout=1.5)
        with self._lock:
            if self._mm is not None:
                try:
                    struct.pack_into("<I", self._mm, 8, OBS_SHM_STATE_STOPPING)
                except Exception:
                    pass
                try:
                    self._mm.close()
                except Exception:
                    pass
                self._mm = None

class IriunDirectShowSink:

    def __init__(self, width: int = 1920, height: int = 1080, fps: int = 30) -> None:
        self.width = width
        self.height = height
        self.fps = fps
        self._lock = threading.Lock()
        self._closed = False
        self._mm: Optional[mmap.mmap] = None
        self._h_evt: Any = None
        self._init_shm()

    def _init_shm(self) -> None:
        try:
            self._mm = mmap.mmap(-1, IRIUN_SHM_SIZE, tagname=IRIUN_SHM_NAME)
            k32 = ctypes.windll.kernel32
            self._h_evt = k32.OpenEventW(0x1F0003, False, IRIUN_EVENT_NAME)
            if not self._h_evt:
                self._h_evt = k32.CreateEventW(None, False, False, IRIUN_EVENT_NAME)
            self._mm.seek(0x2F8D7A4)
            self._mm.write(b"\x01")
            LOG.info("Iriun DirectShow Driver Sink conectado (Global\\242C35CFE1974E5AB3C65625F6B417DD)")
        except Exception as e:
            LOG.debug("Iriun DirectShow driver no disponible: %s", e)
            self._mm = None
            self._h_evt = None

    def configure(self, width: int, height: int, fps: int = 30) -> None:
        with self._lock:
            self.width = width
            self.height = height
            self.fps = max(1, fps)

    def push_bgr(self, bgr: np.ndarray) -> None:
        with self._lock:
            if self._closed:
                return
            if self._mm is None or not self._h_evt:
                self._init_shm()
                if self._mm is None or not self._h_evt:
                    return
            try:
                mm = self._mm
                req_w = struct.unpack("<I", mm[0x2F8DDEC:0x2F8DDEC + 4])[0]
                req_h = struct.unpack("<I", mm[0x2F8DDF0:0x2F8DDF0 + 4])[0]
                req_fmt = struct.unpack("<I", mm[0x2F8DDF8:0x2F8DDF8 + 4])[0]

                target_w = req_w if req_w > 0 else self.width
                target_h = req_h if req_h > 0 else self.height

                h, w = bgr.shape[:2]
                if w != target_w or h != target_h:
                    frame = cv2.resize(bgr, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
                else:
                    frame = bgr

                now = float(time.monotonic())
                if req_fmt == 0:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    raw = rgb.tobytes()
                else:
                    yuy2 = cv2.cvtColor(frame, cv2.COLOR_BGR2YUV_YUY2)
                    raw = yuy2.tobytes()

                mm.seek(0x20)
                mm.write(raw)
                mm.seek(0x17BB044)
                mm.write(struct.pack("<f", now))
                mm.seek(0x17BB048)
                mm.write(struct.pack("<I", 1))
                mm.seek(0x2F8D7A4)
                mm.write(b"\x01")

                ctypes.windll.kernel32.SetEvent(self._h_evt)
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._mm is not None:
                try:
                    self._mm.seek(0x2F8D7A4)
                    self._mm.write(b"\x00")
                    self._mm.close()
                except Exception:
                    pass
                self._mm = None
            if self._h_evt:
                try:
                    ctypes.windll.kernel32.CloseHandle(self._h_evt)
                except Exception:
                    pass
                self._h_evt = None

class UnifiedVirtualCamSink:

    def __init__(self, width: int, height: int, fps: int = 30) -> None:
        self.obs_sink = ObsVirtualCamSink(width, height, fps)
        self.iriun_sink = IriunDirectShowSink(width, height, fps)
        self.width = width
        self.height = height
        self.fps = fps

    @property
    def total_size(self) -> int:
        return self.obs_sink.total_size

    def configure(self, width: int, height: int, fps: int = 30) -> None:
        self.width = width
        self.height = height
        self.fps = fps
        self.obs_sink.configure(width, height, fps)
        self.iriun_sink.configure(width, height, fps)

    def push_nv12_planes(self, y_plane: Any, uv_plane: Any) -> None:
        self.obs_sink.push_nv12_planes(y_plane, uv_plane)

    def push_bgr(self, bgr: np.ndarray) -> None:
        self.obs_sink.push_bgr(bgr)
        self.iriun_sink.push_bgr(bgr)

    def push_nv12(self, nv12: bytes) -> None:
        self.obs_sink.push_nv12(nv12)

    def close(self) -> None:
        self.obs_sink.close()
        self.iriun_sink.close()

def build_streaming_wav_header(sample_rate: int = 48000, channels: int = 2, bits: int = 16) -> bytes:
    byte_rate = sample_rate * channels * (bits // 8)
    block_align = channels * (bits // 8)
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        0x7FFFFFFF,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits,
        b"data",
        0x7FFFFFFF,
    )

class StudioAudioEngine:

    def __init__(self, sample_rate: int = 48000, channels: int = 2) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._ring: deque[bytes] = deque(maxlen=40)
        self.left_dbfs: float = -60.0
        self.right_dbfs: float = -60.0
        self.left_peak: float = -60.0
        self.right_peak: float = -60.0
        self.clipping: bool = False
        self.last_audio_ts: float = 0.0
        self.muted: bool = False
        self._clip_until: float = 0.0
        self._aac_ctx: Optional[av.CodecContext] = None
        self.on_pcm_chunk: Optional[Any] = None

    def ingest_pcm(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes:
            return
        try:
            if len(pcm_bytes) % 2 != 0:
                pcm_bytes = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
            if len(pcm_bytes) < 2:
                return
            now = time.monotonic()
            arr = np.frombuffer(pcm_bytes, dtype=np.int16)
            if len(arr) == 0:
                return
            if self.channels == 2 and len(arr) >= 2:
                usable = (len(arr) // 2) * 2
                stereo = arr[:usable].reshape(-1, 2)
                left = stereo[:, 0].astype(np.float32) / 32768.0
                right = stereo[:, 1].astype(np.float32) / 32768.0
            else:
                left = arr.astype(np.float32) / 32768.0
                right = left

            l_rms = float(np.sqrt(np.mean(left ** 2) + 1e-12))
            r_rms = float(np.sqrt(np.mean(right ** 2) + 1e-12))
            l_peak_val = float(np.max(np.abs(left)))
            r_peak_val = float(np.max(np.abs(right)))

            l_db = max(-60.0, min(0.0, 20.0 * np.log10(max(l_rms, 1e-5))))
            r_db = max(-60.0, min(0.0, 20.0 * np.log10(max(r_rms, 1e-5))))
            l_pk = max(-60.0, min(0.0, 20.0 * np.log10(max(l_peak_val, 1e-5))))
            r_pk = max(-60.0, min(0.0, 20.0 * np.log10(max(r_peak_val, 1e-5))))

            clipped = (l_peak_val >= 0.99 or r_peak_val >= 0.99)
            if clipped:
                self._clip_until = now + 1.2

            with self._cond:
                self.last_audio_ts = now
                self.left_dbfs = round(l_db, 1)
                self.right_dbfs = round(r_db, 1)
                self.left_peak = round(l_pk, 1)
                self.right_peak = round(r_pk, 1)
                self.clipping = (now < self._clip_until)
                if not self.muted:
                    self._ring.append(pcm_bytes)
                cb = self.on_pcm_chunk
                self._cond.notify_all()
            if cb is not None and not self.muted:
                try:
                    cb(pcm_bytes, self.sample_rate, self.channels)
                except Exception:
                    pass
        except Exception as e:
            LOG.debug("Error procesando audio: %s", e)

    def ingest_encoded_or_raw(self, payload: bytes) -> None:
        if len(payload) < 4:
            return
        if payload[:2] == b"\xff\xf1" or payload[:2] == b"\xff\xf9":
            if self._aac_ctx is None:
                try:
                    self._aac_ctx = av.CodecContext.create("aac", "r")
                except Exception:
                    pass
            if self._aac_ctx is not None:
                try:
                    packets = self._aac_ctx.parse(payload)
                    for pkt in packets:
                        for frame in self._aac_ctx.decode(pkt):
                            pcm = frame.to_ndarray()
                            self.ingest_pcm(pcm.tobytes())
                    return
                except Exception:
                    pass
        self.ingest_pcm(payload)

    def get_chunk(self, timeout: float = 0.05) -> bytes:
        with self._cond:
            if not self._ring:
                self._cond.wait(timeout=timeout)
            if self._ring:
                return self._ring.popleft()
            return b""

    def toggle_mute(self) -> bool:
        with self._lock:
            self.muted = not self.muted
            return self.muted

    @property
    def is_muted(self) -> bool:
        with self._lock:
            return bool(self.muted)

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            active = (now - self.last_audio_ts) < 1.0
            return {
                "active": active,
                "left_dbfs": self.left_dbfs if active else -60.0,
                "right_dbfs": self.right_dbfs if active else -60.0,
                "left_peak": self.left_peak if active else -60.0,
                "right_peak": self.right_peak if active else -60.0,
                "clipping": self.clipping if active else False,
                "muted": self.muted,
                "sample_rate": self.sample_rate,
                "channels": self.channels,
            }

class FrameRelayState:

    def __init__(self, sink: Any, initial_cfg: dict[str, Any], qr_url: Optional[str]) -> None:
        self.sink = sink
        self.cfg: dict[str, Any] = dict(initial_cfg)
        self._base_cfg: dict[str, Any] = dict(initial_cfg)
        self.qr_url = qr_url
        h = int(self.cfg["height"])
        w = int(self.cfg["width"])
        self._qr_tile = render_qr_bgr(qr_url, max(180, min(320, h // 3))) if qr_url else None
        self.processor = OpticalImageProcessor()
        try:
            ensure_default_luts(ROOT_DIR / "luts")
        except Exception as lut_exc:
            LOG.debug("Default LUT generation aviso: %s", lut_exc)
        self.recorder = CinemaRecorder(CAPTURES_DIR / "recordings")
        self.audio_engine = StudioAudioEngine()
        self.audio_engine.on_pcm_chunk = self.recorder.submit_audio_pcm
        from ai_faceswap_v2 import FaceSwapEngine
        self.faceswap = FaceSwapEngine()
        if self.cfg.get("faceswap_enabled"):
            self.faceswap.ensure_models_loaded(self.cfg)
            if self.cfg.get("faceswap_face_path"):
                self.faceswap.set_target_face(str(self.cfg["faceswap_face_path"]))
        self.active_serial: Optional[str] = None
        self.active_bundle_id: str = "iriun.usb.webcam"
        self.on_air = False
        self.battery_level: Optional[int] = None
        self.battery_charging: bool = False
        self.battery_external: bool = False
        self.thermal_celsius: Optional[float] = None
        self.thermal_state: str = "unknown"

        self.status_headline = f"iPhone Direct Camera ({w}x{h})"
        self.status_message = "Buscando iPhone conectado por USB..."
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        placeholder = build_waiting_bgr(w, h, self.status_headline, self.status_message, qr_url, self._qr_tile)
        self._latest_bgr = placeholder
        self._latest_raw_bgr: Optional[np.ndarray] = None
        ok, enc = cv2.imencode(".jpg", placeholder, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        self._latest_jpeg = enc.tobytes() if ok else b""

        self.started_at = time.monotonic()
        self.frames_received = 0
        self._render_seq = 1
        self.src_width = 0
        self.src_height = 0
        self.last_fps = 0.0
        self._fps_window_start = time.monotonic()
        self._fps_window_count = 0
        self.source_label = "Esperando"
        self.usb_reconnects = 0
        self.usb_modes: list[list[Any]] = []
        self.usb_connected_at: Optional[float] = None
        self.usb_reconfigure_event = threading.Event()
        self.usb_force_reconnect_event = threading.Event()
        self.usb_reconnect_trigger = threading.Event()

        self._usb_sock: Optional[socket.socket] = None
        self._usb_tx_lock = threading.Lock()
        self._save_timer: Optional[threading.Timer] = None
        self._mjpeg_last_req: float = 0.0
        self._latest_jpeg_seq: int = 0
        self._reproc_event = threading.Event()
        self._reproc_stop = threading.Event()
        self._reproc_thread = threading.Thread(
            target=self._reproc_loop, name="frame-reprocess-worker", daemon=True
        )
        self._reproc_thread.start()

    def _reproc_loop(self) -> None:
        while not self._reproc_stop.is_set():
            if not self._reproc_event.wait(timeout=0.5):
                continue
            self._reproc_event.clear()
            if not self._reproc_stop.is_set():
                self._reprocess_last_frame()

    def _schedule_save(self, immediate: bool = False) -> None:
        if self._save_timer is not None:
            self._save_timer.cancel()
            self._save_timer = None
        if immediate:
            save_config(self._base_cfg, CONFIG_PATH)
            return

        def _flush() -> None:
            with self._lock:
                snap = dict(self._base_cfg)
                self._save_timer = None
            save_config(snap, CONFIG_PATH)

        t = threading.Timer(0.25, _flush)
        t.daemon = True
        t.start()
        self._save_timer = t

    def flush_config(self) -> None:
        self._reproc_stop.set()
        self._reproc_event.set()
        with self._lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            snap = dict(self._base_cfg)
        save_config(snap, CONFIG_PATH)

    @property
    def target_width(self) -> int:
        return int(self.cfg["width"])

    @property
    def target_height(self) -> int:
        return int(self.cfg["height"])

    @property
    def target_fps(self) -> int:
        return int(self.cfg["fps"])

    @property
    def codec_name(self) -> str:
        return str(self.cfg["codec"])

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            return dict(self.cfg)

    def get_base_config(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._base_cfg)

    def get_qr_bgr(self) -> Optional[np.ndarray]:
        return self._qr_tile.copy() if self._qr_tile is not None else None

    def set_usb_socket(self, sock: Optional[socket.socket]) -> None:
        with self._usb_tx_lock:
            self._usb_sock = sock
        with self._lock:
            self.usb_connected_at = time.monotonic() if sock is not None else None

    def send_usb_packet(self, payload: bytes) -> bool:
        with self._usb_tx_lock:
            sock = self._usb_sock
            if sock is None:
                return False
            try:
                sock.sendall(payload)
                return True
            except OSError:
                return False

    def trigger_focus(self, nx: float, ny: float, auto: bool = True) -> bool:
        nx_c = max(0.0, min(1.0, float(nx)))
        ny_c = max(0.0, min(1.0, float(ny)))
        with self._lock:
            self.cfg["focus_mode"] = "auto" if auto else "manual"
            self._schedule_save(immediate=False)
        pkt = struct.pack("<IffI", CMD_FOCUS_TAP, nx_c, ny_c, 1 if auto else 0)
        sent = self.send_usb_packet(pkt)
        LOG.info("USB Focus tap=(%.2f, %.2f) auto=%s sent=%s", nx_c, ny_c, auto, sent)
        return sent

    def set_manual_focus_distance(self, dist: float) -> bool:
        d = round(max(0.0, min(1.0, float(dist))), 3)
        with self._lock:
            self.cfg["focus_mode"] = "manual"
            self.cfg["focus_distance"] = d
            self._schedule_save(immediate=False)
        pkt = struct.pack("<IIf", CMD_FOCUS_DIST, 1, d)
        return self.send_usb_packet(pkt)

    def send_camera_button(self, action_id: int, value: Any = 0) -> bool:
        act = int(action_id)
        if act in (ACTION_EXPOSURE_TIME, ACTION_EXPOSURE_BIAS):
            val_f = float(value)
            pkt = struct.pack("<IIf", CMD_BUTTON_EVENT, act, val_f)
        elif act in (ACTION_ISO, ACTION_WHITE_BALANCE, ACTION_CAMERA_LENS, ACTION_ZOOM, ACTION_CLOSE_APP):
            val_i = int(value)
            pkt = struct.pack("<IIi", CMD_BUTTON_EVENT, act, val_i)
        else:
            pkt = struct.pack("<III", CMD_BUTTON_EVENT, act, 0)

        sent = self.send_usb_packet(pkt)
        LOG.info("USB Camera Button action=%s value=%s sent=%s", act, value, sent)
        return sent

    def toggle_torch(self) -> bool:
        with self._lock:
            new_st = not bool(self.cfg.get("torch", False))
            self.cfg["torch"] = new_st
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_FLASH_TORCH, 0)

    def set_hardware_torch(self, enabled: bool) -> bool:
        with self._lock:
            self.cfg["torch"] = bool(enabled)
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_FLASH_TORCH, 0)

    def flip_camera(self) -> bool:
        return self.send_camera_button(ACTION_FLIP_CAMERA, 0)

    def set_hardware_zoom(self, zoom: float) -> bool:
        z = max(1, min(5, int(round(float(zoom)))))
        with self._lock:
            self.cfg["hw_zoom"] = float(z)
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_ZOOM, z)

    def set_hardware_iso(self, iso: int) -> bool:
        val = -1 if iso <= 0 else max(20, min(3200, int(iso)))
        with self._lock:
            self.cfg["hw_iso"] = val
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_ISO, val)

    def set_hardware_exposure(self, shutter_seconds: float) -> bool:
        val = -1.0 if shutter_seconds <= 0 else max(0.0002, min(0.5, float(shutter_seconds)))
        with self._lock:
            self.cfg["hw_shutter"] = round(val, 5)
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_EXPOSURE_TIME, val)

    def set_hardware_exposure_bias(self, ev: float) -> bool:
        val = round(max(-2.0, min(2.0, float(ev))), 2)
        with self._lock:
            self.cfg["hw_ev_bias"] = val
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_EXPOSURE_BIAS, val)

    def set_hardware_af_lock(self, locked: bool) -> bool:
        val = bool(locked)
        with self._lock:
            self.cfg["hw_af_lock"] = val
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_FOCUS_LOCK, 1 if val else 0)

    def set_shutter_180(self, enabled: bool) -> bool:
        flag = bool(enabled)
        with self._lock:
            self.cfg["hw_shutter_180"] = flag
            cur_fps = max(24, int(self.cfg.get("fps", 30)))
            self._schedule_save(immediate=False)
        if flag:
            return self.set_hardware_exposure(1.0 / (2.0 * float(cur_fps)))
        return self.set_hardware_exposure(-1.0)

    def start_cinema_recording(
        self,
        codec: Optional[str] = None,
        bitrate_mbps: Optional[int] = None,
        container: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            w = int(self.cfg["width"])
            h = int(self.cfg["height"])
            fps = int(self.cfg["fps"])
            use_codec = str(codec or self.cfg.get("rec_codec", "hevc_nvenc"))
            use_br = int(bitrate_mbps if bitrate_mbps is not None else self.cfg.get("rec_bitrate_mbps", 50))
            use_cont = str(container or self.cfg.get("rec_container", "mkv"))
        return self.recorder.start(w, h, fps, codec=use_codec, bitrate_mbps=use_br, container=use_cont)

    def stop_cinema_recording(self) -> dict[str, Any]:
        return self.recorder.stop()

    def recording_status(self) -> dict[str, Any]:
        return self.recorder.status()

    def set_hardware_wb(self, kelvin: int) -> bool:
        val = -1 if kelvin <= 0 else max(2000, min(10000, int(kelvin)))
        with self._lock:
            self.cfg["hw_wb"] = val
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_WHITE_BALANCE, val)

    def set_camera_lens(self, lens_idx: int) -> bool:
        idx = max(0, min(3, int(lens_idx)))
        with self._lock:
            self.cfg["hw_lens"] = idx
            self._schedule_save(immediate=False)
        return self.send_camera_button(ACTION_CAMERA_LENS, idx)

    def toggle_studio_microphone(self) -> bool:
        return self.send_camera_button(ACTION_MIC_TOGGLE, 0)

    def request_usb_reconnect(self) -> None:
        self.usb_force_reconnect_event.set()
        self.usb_reconnect_trigger.set()
        self.set_status("Reiniciando enlace USB y buscando iPhone...")
        with self._usb_tx_lock:
            sock = self._usb_sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
                try:
                    sock.close()
                except Exception:
                    pass

    def capture_snapshot(self) -> Path:
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
        snap = CAPTURES_DIR / f"iphone_cam_{int(time.time())}.png"
        bgr, _ = self.latest_bgr()
        cv2.imwrite(str(snap), bgr)
        LOG.info("Snapshot guardado: %s", snap)
        return snap

    def update_config(self, _persist: bool = True, **changes: Any) -> dict[str, Any]:
        reconf_sink = False
        reconf_usb = False
        reprocess_frame = False
        focus_changed = False

        with self._lock:
            prev_w = int(self.cfg["width"])
            prev_h = int(self.cfg["height"])
            prev_fps = int(self.cfg["fps"])
            prev_codec = str(self.cfg["codec"])

            merged = dict(self.cfg)
            merged.update(changes)
            from config_store import sanitize_config

            new_cfg = sanitize_config(merged)
            self.cfg = new_cfg
            if _persist:
                self._base_cfg = dict(new_cfg)

            if new_cfg["width"] != prev_w or new_cfg["height"] != prev_h or new_cfg["fps"] != prev_fps:
                reconf_sink = True
                reconf_usb = True
                self.status_headline = f"iPhone Direct Camera ({new_cfg['width']}x{new_cfg['height']})"
            if new_cfg["codec"] != prev_codec:
                reconf_usb = True
            if _persist:
                self._schedule_save(immediate=bool(reconf_usb or len(changes) >= 10))
            if "focus_distance" in changes or "focus_mode" in changes:
                focus_changed = True
            reprocess_frame = True

        if reconf_sink:
            self.sink.configure(int(new_cfg["width"]), int(new_cfg["height"]), int(new_cfg["fps"]))
        if reconf_usb:
            self.usb_reconfigure_event.set()
            if bool(new_cfg.get("hw_shutter_180", False)) and int(new_cfg["fps"]) != prev_fps:
                self.set_hardware_exposure(1.0 / (2.0 * float(max(24, int(new_cfg["fps"])))))
        if focus_changed:
            if new_cfg["focus_mode"] == "manual":
                self.send_usb_packet(struct.pack("<IIf", CMD_FOCUS_DIST, 1, float(new_cfg["focus_distance"])))
            else:
                self.send_usb_packet(struct.pack("<IIf", CMD_FOCUS_DIST, 0, 0.0))
        if "faceswap_enabled" in changes or "faceswap_face_path" in changes:
            if new_cfg.get("faceswap_enabled"):
                self.faceswap.ensure_models_loaded(new_cfg)
            if new_cfg.get("faceswap_face_path"):
                self.faceswap.set_target_face(str(new_cfg["faceswap_face_path"]))
        if reprocess_frame:
            self._reproc_event.set()
        return new_cfg

    def reset_config(self) -> dict[str, Any]:
        return self.update_config(**DEFAULT_CONFIG)

    def _reprocess_last_frame(self) -> None:
        with self._lock:
            raw = self._latest_raw_bgr.copy() if self._latest_raw_bgr is not None else None
            cfg = dict(self.cfg)
            has_live = self.frames_received > 0 and raw is not None
        if cfg.get("blank"):
            w, h = int(cfg["width"]), int(cfg["height"])
            black = np.full((h, w, 3), (8, 10, 14), dtype=np.uint8)
            self.sink.push_bgr(black)
            ok, enc = cv2.imencode(".jpg", black, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            with self._cond:
                self._latest_bgr = black
                if ok:
                    self._latest_jpeg = enc.tobytes()
                self._render_seq += 1
                self._cond.notify_all()
            return
        if has_live and raw is not None:
            self._commit_processed_bgr(raw, jpeg_bytes=None, source_label=self.source_label, count_frame=False)
        else:
            self.set_status(self.status_message)

    def set_status(self, message: str, headline: Optional[str] = None) -> None:
        with self._lock:
            self.status_message = message
            if headline is not None:
                self.status_headline = headline
            w, h = int(self.cfg["width"]), int(self.cfg["height"])
            if self.frames_received == 0 and not self.cfg.get("blank"):
                card = build_waiting_bgr(w, h, self.status_headline, self.status_message, self.qr_url, self._qr_tile)
                self._latest_bgr = card
                ok, enc = cv2.imencode(".jpg", card, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                if ok:
                    self._latest_jpeg = enc.tobytes()
                self._render_seq += 1
                self._cond.notify_all()

    def set_usb_modes(self, modes: list[tuple[int, int, float]]) -> None:
        with self._lock:
            self.usb_modes = [[int(w), int(h), round(float(f), 1)] for w, h, f in modes]

    def reset_waiting(self, message: str, count_disconnect: bool = False) -> None:
        with self._lock:
            if count_disconnect and self.frames_received > 0:
                self.usb_reconnects += 1
            self.frames_received = 0
            self.last_fps = 0.0
            self.src_width = 0
            self.src_height = 0
            self.source_label = "Esperando"
            self.usb_connected_at = None
        self.set_status(message)

    def ingest_video_frame(self, frame: Any, source_label: str = "USB") -> None:
        fw, fh = frame.width, frame.height
        with self._lock:
            cfg = dict(self.cfg)
            identity = is_optical_identity(cfg, fw, fh)

        fmt = getattr(frame.format, "name", "")
        if identity and fmt == "nv12":
            try:
                y_plane = frame.planes[0]
                uv_plane = frame.planes[1]
                self.sink.push_nv12_planes(y_plane, uv_plane)
                bgr = frame.to_ndarray(format="bgr24")
                if hasattr(self.sink, "iriun_sink"):
                    self.sink.iriun_sink.push_bgr(bgr)
                self._commit_processed_bgr(
                    bgr,
                    jpeg_bytes=None,
                    source_label=source_label,
                    count_frame=True,
                    skip_sink=True,
                )
                return
            except Exception as e:
                LOG.debug("Fallo de push Zero-Copy NV12: %s", e)

        bgr = frame.to_ndarray(format="bgr24")
        self._commit_processed_bgr(
            bgr,
            jpeg_bytes=None,
            source_label=source_label,
            count_frame=True,
            skip_sink=False,
        )

    def ingest_jpeg(self, jpeg_bytes: bytes, source_label: str = "Safari-HTTPS") -> None:
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is not None:
            self.ingest_bgr(bgr, jpeg_bytes=jpeg_bytes, source_label=source_label)

    def ingest_bgr(self, bgr: np.ndarray, jpeg_bytes: Optional[bytes] = None, source_label: str = "Stream") -> None:
        self._commit_processed_bgr(bgr, jpeg_bytes=jpeg_bytes, source_label=source_label, count_frame=True, skip_sink=False)

    def _commit_processed_bgr(
        self,
        raw_bgr: np.ndarray,
        jpeg_bytes: Optional[bytes],
        source_label: str,
        count_frame: bool,
        skip_sink: bool = False,
    ) -> None:
        sh, sw = raw_bgr.shape[:2]
        with self._lock:
            cfg = dict(self.cfg)
            self._latest_raw_bgr = raw_bgr
            is_first_frame = (self.frames_received == 0)
        tw, th = int(cfg["width"]), int(cfg["height"])
        if is_first_frame:
            python_startup_latency = time.perf_counter() - PROCESS_START_PERF
            exe_start_ns_str = os.environ.get("IPHONE_CAM_EXE_START_NS")
            exe_latency = None
            if exe_start_ns_str:
                try:
                    exe_start_ns = int(exe_start_ns_str)
                    now_ns = time.time_ns()
                    exe_latency = (now_ns - exe_start_ns) / 1e9
                except Exception:
                    pass

            if exe_latency is not None:
                LOG.info(
                    "Primer frame decodificado: resolucion nativa sensor=%sx%s (salida configurada=%sx%s) fuente=%s ZeroCopy=%s (latencia_desde_exe=%.3f s, latencia_desde_python=%.3f s)",
                    sw, sh, tw, th, source_label, skip_sink, exe_latency, python_startup_latency,
                )
                try:
                    LOG_DIR.mkdir(parents=True, exist_ok=True)
                    (LOG_DIR / "last_startup_latency.txt").write_text(
                        f"exe={exe_latency:.4f} python={python_startup_latency:.4f}\n", encoding="utf-8"
                    )
                except Exception:
                    pass
            else:
                LOG.info(
                    "Primer frame decodificado: resolucion nativa sensor=%sx%s (salida configurada=%sx%s) fuente=%s ZeroCopy=%s (latencia_desde_python=%.3f s)",
                    sw, sh, tw, th, source_label, skip_sink, python_startup_latency,
                )
                try:
                    LOG_DIR.mkdir(parents=True, exist_ok=True)
                    (LOG_DIR / "last_startup_latency.txt").write_text(
                        f"python={python_startup_latency:.4f}\n", encoding="utf-8"
                    )
                except Exception:
                    pass

        if cfg.get("blank"):
            out_bgr = np.full((th, tw, 3), (8, 10, 14), dtype=np.uint8)
            jpeg_bytes = None
            if not skip_sink:
                self.sink.push_bgr(out_bgr)
        else:
            if skip_sink:
                out_bgr = raw_bgr
            else:
                t0 = time.perf_counter()
                out_bgr = self.processor.process(raw_bgr, cfg, tw, th)
                t1 = time.perf_counter()
                if cfg.get("faceswap_enabled") and self.faceswap.is_ready():
                    out_bgr = self.faceswap.swap_frame(out_bgr, cfg)
                    if getattr(self.faceswap, "last_applied", False):
                        jpeg_bytes = None
                t2 = time.perf_counter()
                self.sink.push_bgr(out_bgr)
                t3 = time.perf_counter()

                if hasattr(self.faceswap, "telemetry"):
                    self.faceswap.telemetry.stage("process", (t1 - t0) * 1e3)
                    self.faceswap.telemetry.stage("sink", (t3 - t2) * 1e3)

                if self.recorder.is_recording:
                    self.recorder.submit_bgr(out_bgr)

                if (cfg.get("faceswap_enabled") and self.faceswap.is_ready()) or cfg.get("debug_osd", False):
                    if hasattr(self.faceswap, "draw_osd_if_enabled"):
                        out_bgr = self.faceswap.draw_osd_if_enabled(out_bgr, cfg)

                if jpeg_bytes is not None and out_bgr is not raw_bgr:
                    jpeg_bytes = None
        if skip_sink and not cfg.get("blank") and self.recorder.is_recording:
            self.recorder.submit_bgr(out_bgr)
        now = time.monotonic()
        mjpeg_active = (now - self._mjpeg_last_req) < 3.0
        new_jpeg: Optional[bytes] = None
        if jpeg_bytes is not None:
            new_jpeg = jpeg_bytes
        elif mjpeg_active:
            ok, enc = cv2.imencode(".jpg", out_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
            if ok:
                new_jpeg = enc.tobytes()

        with self._cond:
            self._latest_bgr = out_bgr
            if new_jpeg is not None:
                self._latest_jpeg = new_jpeg
            self.src_width = sw
            self.src_height = sh
            self.source_label = source_label
            self.status_message = "Privacidad (Blank)" if cfg.get("blank") else f"En vivo ({source_label})"
            if count_frame:
                self.frames_received += 1
                self._fps_window_count += 1
                dt = now - self._fps_window_start
                if dt >= 1.0:
                    self.last_fps = round(self._fps_window_count / dt, 1)
                    self._fps_window_start = now
                    self._fps_window_count = 0
            self._render_seq += 1
            if new_jpeg is not None:
                self._latest_jpeg_seq = self._render_seq
            self._cond.notify_all()

    def latest_bgr(self) -> tuple[np.ndarray, dict[str, Any]]:
        with self._lock:
            return self._latest_bgr.copy(), self._stats_unlocked()

    def latest_preview_rgb(
        self,
        max_w: int,
        max_h: int,
        seen_seq: int,
        zoom_mode: bool = False,
        zoom_center: tuple[float, float] = (0.5, 0.5),
    ) -> tuple[Optional[np.ndarray], tuple[int, int], dict[str, Any], int]:
        with self._lock:
            st = self._stats_unlocked()
            seq = self._render_seq
            scope_mode = str(self.cfg.get("scope_mode", "off") or "off")
            if seq == seen_seq and not zoom_mode:
                return None, (0, 0), st, seq
            bgr = self._latest_bgr
        ih, iw = bgr.shape[:2]

        if zoom_mode and iw > 0 and ih > 0:
            cw = min(max_w, iw)
            ch = min(max_h, ih)
            zx, zy = zoom_center
            cx = int(round(zx * iw))
            cy = int(round(zy * ih))
            x1 = max(0, min(iw - cw, cx - cw // 2))
            y1 = max(0, min(ih - ch, cy - ch // 2))
            crop = bgr[y1 : y1 + ch, x1 : x1 + cw]
            rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
            if scope_mode != "off":
                rgb = apply_cinema_scopes(rgb, scope_mode)
            return rgb, (cw, ch), st, seq

        scale = min(max_w / max(1, iw), max_h / max(1, ih))
        dw = max(2, int(iw * scale))
        dh = max(2, int(ih * scale))
        interp = cv2.INTER_AREA if (dw < iw or dh < ih) else cv2.INTER_LINEAR
        small = cv2.resize(bgr, (dw, dh), interpolation=interp) if (dw, dh) != (iw, ih) else bgr
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        if scope_mode != "off":
            rgb = apply_cinema_scopes(rgb, scope_mode)
        return rgb, (dw, dh), st, seq

    def wait_next_jpeg(self, last_count: int, timeout: float = 0.5) -> tuple[bytes, int]:
        with self._cond:
            self._mjpeg_last_req = time.monotonic()
            if self._render_seq == last_count:
                self._cond.wait(timeout=timeout)
                self._mjpeg_last_req = time.monotonic()
            seq = self._render_seq
            if self._latest_jpeg_seq == seq:
                return self._latest_jpeg, seq
            bgr = self._latest_bgr
        ok, enc = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
        if ok:
            raw = enc.tobytes()
            with self._cond:
                if self._render_seq == seq:
                    self._latest_jpeg = raw
                    self._latest_jpeg_seq = seq
            return raw, seq
        return self._latest_jpeg, seq

    def set_telemetry(
        self,
        level: Optional[int],
        charging: bool,
        external: bool,
        temp_c: Optional[float],
        thermal_state: str,
    ) -> None:
        with self._lock:
            self.battery_level = level
            self.battery_charging = charging
            self.battery_external = external
            self.thermal_celsius = temp_c
            self.thermal_state = thermal_state

    def toggle_on_air(self) -> bool:
        with self._lock:
            self.on_air = not self.on_air
            return self.on_air

    def set_on_air(self, value: bool) -> None:
        with self._lock:
            self.on_air = bool(value)

    def _stats_unlocked(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "frames": self.frames_received,
            "source_width": self.src_width,
            "source_height": self.src_height,
            "virtualcam_width": int(self.cfg["width"]),
            "virtualcam_height": int(self.cfg["height"]),
            "target_fps": int(self.cfg["fps"]),
            "codec": str(self.cfg["codec"]),
            "fps": self.last_fps,
            "source": self.source_label,
            "status": self.status_message,
            "mirror": bool(self.cfg["mirror"]),
            "uptime_s": round(now - self.started_at, 1),
            "usb_uptime_s": round(now - self.usb_connected_at, 1) if self.usb_connected_at else 0.0,
            "usb_reconnects": self.usb_reconnects,
            "usb_modes": self.usb_modes,
            "battery_level": self.battery_level,
            "battery_charging": self.battery_charging,
            "battery_external": self.battery_external,
            "thermal_celsius": self.thermal_celsius,
            "thermal_state": self.thermal_state,
            "on_air": self.on_air,
            "audio": self.audio_engine.get_stats(),
            "recording": self.recorder.status(),
            "cinema_ms": round(self.processor.cinema.last_process_ms, 2),
            "faceswap": {
                "ready": self.faceswap.is_ready(),
                "loading": self.faceswap.is_loading,
                "error": self.faceswap.load_error,
                "inference_ms": self.faceswap.last_inference_ms,
                "telemetry": self.faceswap.telemetry.snapshot() if hasattr(self.faceswap, "telemetry") else {},
            },
            "config": dict(self.cfg),
        }

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return self._stats_unlocked()

def render_safari_capture_html(target_w: int, target_h: int, target_fps: int) -> str:
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
<title>iPhone Camara Web Directa</title>
<style>
  :root {{
    color-scheme: dark;
    --bg: #0b0d10;
    --panel: #141820;
    --text: #f3f5f8;
    --accent: #38bdf8;
    --ok: #22c55e;
    --warn: #f59e0b;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    min-height: 100dvh; display: flex; flex-direction: column;
  }}
  .stage {{ position: relative; flex: 1; min-height: 58dvh; background: #000; overflow: hidden; }}
  video {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .hud {{
    position: absolute; left: 12px; right: 12px; top: 12px;
    background: rgba(11, 13, 16, 0.78); padding: 10px 14px; border-radius: 12px;
    font-size: 13px; line-height: 1.45;
  }}
  .controls {{ background: var(--panel); padding: 14px; display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
  button, select {{
    width: 100%; padding: 12px 10px; border-radius: 10px; border: 0;
    font-size: 15px; font-weight: 600; background: #232a36; color: var(--text);
  }}
  button.primary {{ grid-column: span 2; background: var(--accent); color: #06131f; }}
  button.stop {{ grid-column: span 2; background: #dc2626; color: #fff; }}
  .status-ok {{ color: var(--ok); font-weight: 700; }}
  .status-warn {{ color: var(--warn); font-weight: 700; }}
</style>
</head>
<body>
  <div class="stage">
    <video id="preview" autoplay playsinline muted></video>
    <div class="hud">
      <div>Estado: <span id="conn" class="status-warn">Listo para iniciar</span></div>
      <div>Sensor Safari real: <span id="res">-</span></div>
      <div>Salida OBS: {target_w}x{target_h} | FPS envio: <span id="fps">0</span></div>
    </div>
  </div>
  <div class="controls">
    <select id="preset">
      <option value="2560x1440">Ideal 2K (2560x1440)</option>
      <option value="1920x1080">Ideal Full HD (1920x1080)</option>
      <option value="1280x720">Ideal HD (1280x720)</option>
    </select>
    <select id="facing">
      <option value="environment">Camara Trasera</option>
      <option value="user">Camara Frontal</option>
    </select>
    <button id="toggleBtn" class="primary">Iniciar Camara Directa</button>
  </div>
<script>
const video = document.getElementById("preview");
const connEl = document.getElementById("conn");
const resEl = document.getElementById("res");
const fpsEl = document.getElementById("fps");
const presetEl = document.getElementById("preset");
const facingEl = document.getElementById("facing");
const toggleBtn = document.getElementById("toggleBtn");
presetEl.value = "{target_w}x{target_h}";
if (!presetEl.value) presetEl.value = "2560x1440";

let stream = null, ws = null, running = false, inFlight = false, sentCount = 0;
let lastFpsTick = performance.now(), wakeLock = null;
const canvas = document.createElement("canvas");
const ctx = canvas.getContext("2d", {{ alpha: false }});

function setConn(text, ok) {{
  connEl.textContent = text;
  connEl.className = ok ? "status-ok" : "status-warn";
}}
function stopAll() {{
  running = false; inFlight = false;
  if (ws) {{ try {{ ws.close(); }} catch (_e) {{}} ws = null; }}
  if (stream) {{ for (const t of stream.getTracks()) t.stop(); stream = null; }}
  if (wakeLock) {{ try {{ wakeLock.release(); }} catch (_e) {{}} wakeLock = null; }}
  toggleBtn.textContent = "Iniciar Camara Directa";
  toggleBtn.className = "primary";
  setConn("Detenido", false);
}}
async function captureLoop() {{
  if (!running) return;
  const interval = {max(16, int(1000 // max(1, target_fps)))};
  if (ws && ws.readyState === WebSocket.OPEN && !inFlight && video.videoWidth > 0 && video.videoHeight > 0) {{
    inFlight = true;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    resEl.textContent = canvas.width + "x" + canvas.height;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(async (blob) => {{
      try {{
        if (blob && ws && ws.readyState === WebSocket.OPEN && ws.bufferedAmount < 1048576) {{
          ws.send(await blob.arrayBuffer());
          sentCount += 1;
          const now = performance.now();
          if (now - lastFpsTick >= 1000) {{
            fpsEl.textContent = Math.round((sentCount * 1000) / (now - lastFpsTick));
            sentCount = 0;
            lastFpsTick = now;
          }}
        }}
      }} finally {{ inFlight = false; }}
    }}, "image/jpeg", 0.88);
  }}
  setTimeout(captureLoop, interval);
}}
async function startAll() {{
  stopAll();
  const [wStr, hStr] = presetEl.value.split("x");
  setConn("Solicitando permiso de camara...", false);
  try {{
    stream = await navigator.mediaDevices.getUserMedia({{
      audio: false,
      video: {{
        facingMode: {{ ideal: facingEl.value }},
        width: {{ ideal: parseInt(wStr, 10) }},
        height: {{ ideal: parseInt(hStr, 10) }},
        frameRate: {{ ideal: {target_fps}, max: 60 }}
      }}
    }});
  }} catch (err) {{ setConn("Error camara: " + err.message, false); return; }}
  video.srcObject = stream;
  await video.play();
  if ("wakeLock" in navigator) {{ try {{ wakeLock = await navigator.wakeLock.request("screen"); }} catch (_e) {{}} }}
  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  ws = new WebSocket(proto + location.host + "/ws/upload");
  ws.binaryType = "arraybuffer";
  ws.onopen = () => {{
    running = true;
    toggleBtn.textContent = "Detener Camara";
    toggleBtn.className = "stop";
    setConn("Transmitiendo hacia Windows / OBS", true);
    captureLoop();
  }};
  ws.onclose = () => {{ if (running) setConn("Conexion cerrada - pulsa Iniciar", false); }};
  ws.onerror = () => setConn("Error WebSocket", false);
}}
toggleBtn.addEventListener("click", () => running ? stopAll() : startAll());
presetEl.addEventListener("change", () => {{ if (running) startAll(); }});
facingEl.addEventListener("change", () => {{ if (running) startAll(); }});
</script>
</body>
</html>
"""

def render_dashboard_html(https_urls: list[str], preview_port: int) -> str:
    url_items = "".join(f"<li><code>{html.escape(u)}</code></li>" for u in https_urls)
    first_url = https_urls[0] if https_urls else "https://127.0.0.1:8443/"
    presets_opts = "".join(
        f'<option value="{p["width"]}x{p["height"]}">{html.escape(p["label"])} ({p["width"]}x{p["height"]})</option>'
        for p in RESOLUTION_PRESETS
    )
    look_btns = "".join(
        f'<button type="button" class="seg" data-look=\'{html.escape(json_dump_inline(p["values"]))}\'>{html.escape(p["label"])}</button>'
        for p in LOOK_PRESETS
    )
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>iPhone Studio Camera</title>
<style>
  :root {{
    color-scheme: dark;
    --bg: #0d0d0f;
    --card: #1c1c1e;
    --elev: #2c2c2e;
    --hairline: #2e2e32;
    --blue: #0a84ff;
    --green: #34c759;
    --red: #ff453a;
    --text: #f5f5f7;
    --muted: #98989f;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px;
    background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  .layout {{ max-width: 1280px; margin: 0 auto; display: grid; grid-template-columns: 1fr 380px; gap: 20px; }}
  @media (max-width: 960px) {{ .layout {{ grid-template-columns: 1fr; }} }}
  .card {{ background: var(--card); border-radius: 16px; padding: 18px; }}
  .stack {{ display: grid; gap: 16px; align-content: start; }}
  h1, h2 {{ margin: 0 0 12px 0; font-size: 16px; font-weight: 600; color: var(--text); letter-spacing: -0.01em; }}
  .title {{ font-size: 14px; font-weight: 600; color: var(--text); margin-bottom: 12px; }}
  code {{ background: #121214; padding: 4px 8px; border-radius: 8px; color: #64d2ff; font-size: 12px; }}
  img.feed {{ width: 100%; border-radius: 12px; background: #000; display: block; cursor: crosshair; }}
  .row {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; margin: 10px 0 4px; font-size: 13px; color: var(--text); }}
  .val {{ color: var(--muted); font-variant-numeric: tabular-nums; font-size: 12px; }}
  select, button {{
    width: 100%; background: var(--elev); color: var(--text); border: 0;
    border-radius: 10px; padding: 10px 12px; font-size: 13px; cursor: pointer;
    transition: background 0.15s ease;
  }}
  button:hover {{ background: #3a3a3c; }}
  button.primary {{ background: var(--blue); color: #fff; font-weight: 600; }}
  button.primary:hover {{ background: #2691ff; }}
  button.active-green {{ background: var(--green); color: #051b0c; font-weight: 600; }}
  button.danger {{ background: rgba(255,69,58,0.16); color: var(--red); font-weight: 600; }}
  button.danger:hover {{ background: rgba(255,69,58,0.28); }}
  .seg-bar {{ display: flex; gap: 4px; background: #141416; padding: 4px; border-radius: 11px; margin-bottom: 12px; }}
  .seg {{ flex: 1; padding: 7px 6px; font-size: 12px; background: transparent; color: var(--muted); border-radius: 8px; }}
  .seg:hover {{ background: rgba(255,255,255,0.06); color: var(--text); }}
  input[type=range] {{ width: 100%; accent-color: var(--blue); cursor: pointer; }}
  .btn-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; margin-top: 8px; }}
  .telemetry {{ font-size: 13px; color: var(--muted); line-height: 1.55; margin-top: 10px; }}
</style>
</head>
<body>
  <div class="layout">
    <div class="stack">
      <div class="card">
        <h1>iPhone Studio Camera (Toca el video para enfocar)</h1>
        <img id="liveFeed" class="feed" src="/stream.mjpg" alt="Vista previa" />
        <p id="telemetry" class="telemetry">Conectando...</p>
      </div>
      <div class="card">
        <h2>Salida OBS Studio y Safari</h2>
        <div class="telemetry">
          <div>Camara Virtual Windows: <code>OBS Virtual Camera</code></div>
          <div>Fuente Multimedia / MJPEG: <code>http://127.0.0.1:{preview_port}/stream.mjpg</code></div>
          <div>Navegador OBS limpio: <code>http://127.0.0.1:{preview_port}/obs</code></div>
          <div>Safari inalambrico:</div>
          <ul>{url_items}</ul>
          <div>Certificado CA opcional: <code>{html.escape(first_url)}ca.cer</code></div>
        </div>
      </div>
    </div>

    <div class="stack">
      <div class="card">
        <div class="title">Estilos de Imagen</div>
        <div class="seg-bar">{look_btns}</div>
        <div class="row"><span>Apertura / Luz (EV)</span><span class="val" id="v_exposure_ev">0.00</span></div>
        <input id="exposure_ev" type="range" min="-2" max="2" step="0.05" value="0" />
        <div class="row"><span>Brillo</span><span class="val" id="v_brightness">0</span></div>
        <input id="brightness" type="range" min="-50" max="50" step="1" value="0" />
        <div class="row"><span>Contraste</span><span class="val" id="v_contrast">1.00</span></div>
        <input id="contrast" type="range" min="0.5" max="2" step="0.02" value="1" />
        <div class="row"><span>Ganancia (Sombras)</span><span class="val" id="v_gain">1.00</span></div>
        <input id="gain" type="range" min="0.5" max="2" step="0.02" value="1" />
        <div class="row"><span>Gamma</span><span class="val" id="v_gamma">1.00</span></div>
        <input id="gamma" type="range" min="0.5" max="2.2" step="0.05" value="1" />
        <div class="row"><span>Color (Saturacion)</span><span class="val" id="v_saturation">1.00</span></div>
        <input id="saturation" type="range" min="0" max="2" step="0.02" value="1" />
        <div class="row"><span>Calidez (Temperatura)</span><span class="val" id="v_temperature">0</span></div>
        <input id="temperature" type="range" min="-50" max="50" step="1" value="0" />
        <div class="row"><span>Nitidez</span><span class="val" id="v_sharpness">0.00</span></div>
        <input id="sharpness" type="range" min="0" max="2" step="0.05" value="0" />
      </div>

      <div class="card">
        <div class="title">Formato y Enfoque</div>
        <select id="resPreset">{presets_opts}</select>
        <div class="btn-grid">
          <select id="codecSel"><option value="h264">H.264 (Baja latencia)</option><option value="hevc">HEVC (Alta compresion)</option></select>
          <select id="fpsSel"><option value="60">60 FPS</option><option value="30">30 FPS</option><option value="24">24 FPS</option></select>
          <select id="fitSel"><option value="cover">Llenar pantalla</option><option value="contain">Completo sin recorte</option></select>
          <select id="rotSel"><option value="0">Rotacion 0°</option><option value="90">Rotacion 90°</option><option value="180">Rotacion 180°</option><option value="270">Rotacion 270°</option></select>
        </div>
        <div style="margin-top:10px;">
          <select id="focusModeSel"><option value="auto">Enfoque Automatico (iOS)</option><option value="manual">Enfoque Manual (USB)</option></select>
        </div>
        <div class="row"><span>Distancia de Enfoque</span><span class="val" id="v_focus_distance">0.50</span></div>
        <input id="focus_distance" type="range" min="0" max="1" step="0.02" value="0.5" />
        <div class="btn-grid">
          <button id="mirrorBtn">Modo Espejo</button>
          <button id="blankBtn">Pantalla Negra</button>
          <button id="snapBtn" class="primary">Capturar Foto</button>
          <button id="reconnBtn">Reconectar USB</button>
          <button id="resetBtn" class="danger" style="grid-column:span 2">Restablecer Valores de Fabrica</button>
        </div>
      </div>
    </div>
  </div>
<script>
const sliderKeys = ["exposure_ev","brightness","contrast","gain","gamma","saturation","temperature","sharpness","focus_distance"];
let stateCfg = {{}};
let sliderTimer = null;
let pendingPatch = {{}};

async function postCfg(patch) {{
  const r = await fetch("/api/config", {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify(patch)
  }});
  stateCfg = await r.json();
  syncControls(stateCfg);
}}

function queuePatch(patch) {{
  Object.assign(pendingPatch, patch);
  if (sliderTimer) return;
  sliderTimer = setTimeout(async () => {{
    sliderTimer = null;
    const p = pendingPatch;
    pendingPatch = {{}};
    await postCfg(p);
  }}, 55);
}}

function syncControls(c) {{
  if (!c || !c.width) return;
  document.getElementById("resPreset").value = `${{c.width}}x${{c.height}}`;
  document.getElementById("codecSel").value = c.codec;
  document.getElementById("fpsSel").value = String(c.fps);
  document.getElementById("fitSel").value = c.fit_mode;
  document.getElementById("rotSel").value = String(c.rotation);
  document.getElementById("focusModeSel").value = c.focus_mode;
  const mb = document.getElementById("mirrorBtn");
  mb.textContent = "Espejo: " + (c.mirror ? "Activo" : "Inactivo");
  mb.className = c.mirror ? "active-green" : "";
  const bb = document.getElementById("blankBtn");
  bb.textContent = "Pantalla Negra: " + (c.blank ? "Activa" : "No");
  bb.className = c.blank ? "danger" : "";
  for (const k of sliderKeys) {{
    const el = document.getElementById(k);
    if (document.activeElement !== el) el.value = c[k];
    document.getElementById("v_" + k).textContent = c[k];
  }}
}}

document.querySelectorAll("[data-look]").forEach(btn => {{
  btn.addEventListener("click", () => postCfg(JSON.parse(btn.dataset.look)));
}});
document.getElementById("resPreset").addEventListener("change", (e) => {{
  const [w, h] = e.target.value.split("x").map(Number);
  postCfg({{width: w, height: h}});
}});
document.getElementById("codecSel").addEventListener("change", (e) => postCfg({{codec: e.target.value}}));
document.getElementById("fpsSel").addEventListener("change", (e) => postCfg({{fps: Number(e.target.value)}}));
document.getElementById("fitSel").addEventListener("change", (e) => postCfg({{fit_mode: e.target.value}}));
document.getElementById("rotSel").addEventListener("change", (e) => postCfg({{rotation: Number(e.target.value)}}));
document.getElementById("focusModeSel").addEventListener("change", (e) => postCfg({{focus_mode: e.target.value}}));

for (const k of sliderKeys) {{
  const el = document.getElementById(k);
  el.addEventListener("input", () => {{
    document.getElementById("v_" + k).textContent = el.value;
    if (k === "focus_distance") {{
      queuePatch({{focus_mode: "manual", focus_distance: Number(el.value)}});
    }} else {{
      queuePatch({{[k]: Number(el.value)}});
    }}
  }});
}}

document.getElementById("mirrorBtn").addEventListener("click", () => postCfg({{mirror: !stateCfg.mirror}}));
document.getElementById("blankBtn").addEventListener("click", () => postCfg({{blank: !stateCfg.blank}}));
document.getElementById("snapBtn").addEventListener("click", () => fetch("/api/snapshot", {{method: "POST"}}));
document.getElementById("reconnBtn").addEventListener("click", () => fetch("/api/action", {{
  method: "POST", headers: {{"Content-Type": "application/json"}}, body: JSON.stringify({{action: "reconnect_usb"}})
}}));
document.getElementById("resetBtn").addEventListener("click", async () => {{
  const r = await fetch("/api/reset", {{method: "POST"}});
  stateCfg = await r.json();
  syncControls(stateCfg);
}});

document.getElementById("liveFeed").addEventListener("click", async (ev) => {{
  const rect = ev.target.getBoundingClientRect();
  const nx = (ev.clientX - rect.left) / rect.width;
  const ny = (ev.clientY - rect.top) / rect.height;
  await fetch("/api/focus", {{
    method: "POST", headers: {{"Content-Type": "application/json"}}, body: JSON.stringify({{x: nx, y: ny, auto: true}})
  }});
}});

async function pollStats() {{
  try {{
    const r = await fetch("/api/stats");
    const s = await r.json();
    stateCfg = s.config || stateCfg;
    syncControls(stateCfg);
    document.getElementById("telemetry").textContent =
      `${{s.status}}  |  Sensor ${{s.source_width}}x${{s.source_height}}  |  OBS ${{s.virtualcam_width}}x${{s.virtualcam_height}} @ ${{s.fps}} fps (${{s.codec.toUpperCase()}})  |  USB activo ${{s.usb_uptime_s}}s`;
  }} catch (_e) {{}}
}}
setInterval(pollStats, 1000);
pollStats();
</script>
</body>
</html>
"""

def json_dump_inline(obj: Any) -> str:
    import json

    return json.dumps(obj, separators=(",", ":"))

def build_https_app(state: FrameRelayState, ca_cert_path: Path, width: int, height: int, fps: int) -> FastAPI:
    app = FastAPI(title="iPhone Direct Camera HTTPS • by Moncayo")
    ca_bytes = ca_cert_path.read_bytes()
    page_html = render_safari_capture_html(width, height, fps)

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return page_html

    @app.get("/ca.cer")
    async def download_ca() -> Response:
        return Response(content=ca_bytes, media_type="application/x-x509-ca-cert")

    @app.websocket("/ws/upload")
    async def ws_upload(ws: WebSocket) -> None:
        await ws.accept()
        try:
            while True:
                msg = await ws.receive()
                data = msg.get("bytes")
                if data:
                    await asyncio.to_thread(state.ingest_jpeg, data, "Safari-HTTPS")
        except (WebSocketDisconnect, Exception):
            return

    return app

def build_local_preview_app(state: FrameRelayState, https_urls: list[str], preview_port: int) -> FastAPI:
    app = FastAPI(title="iPhone Studio Camera Engine • by Moncayo")
    dash_html = render_dashboard_html(https_urls, preview_port)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> str:
        return dash_html

    @app.get("/obs", response_class=HTMLResponse)
    async def obs_clean_source() -> str:
        return (
            "<!DOCTYPE html><html><body style='margin:0;background:#000;overflow:hidden;'>"
            "<img src='/stream.mjpg' style='width:100vw;height:100vh;object-fit:contain;display:block;' />"
            "</body></html>"
        )

    @app.get("/api/stats")
    async def api_stats() -> dict[str, Any]:
        return state.stats()

    @app.get("/api/config")
    async def api_get_config() -> dict[str, Any]:
        return state.get_config()

    @app.post("/api/config")
    async def api_post_config(req: Request) -> dict[str, Any]:
        payload = await req.json()
        if not isinstance(payload, dict):
            return state.get_config()
        return state.update_config(**payload)

    @app.post("/api/focus")
    async def api_focus(req: Request) -> dict[str, Any]:
        payload = await req.json()
        x = float(payload.get("x", 0.5))
        y = float(payload.get("y", 0.5))
        auto = bool(payload.get("auto", True))
        sent = state.trigger_focus(x, y, auto=auto)
        return {"ok": sent, "x": x, "y": y, "auto": auto}

    @app.post("/api/snapshot")
    async def api_snapshot() -> dict[str, Any]:
        snap = state.capture_snapshot()
        return {"ok": True, "path": str(snap)}

    @app.post("/api/reset")
    async def api_reset() -> dict[str, Any]:
        return state.reset_config()

    @app.post("/api/action")
    async def api_action(req: Request) -> dict[str, Any]:
        payload = await req.json()
        action = str(payload.get("action", ""))
        if action == "reconnect_usb":
            state.request_usb_reconnect()
            return {"ok": True}
        if action == "mirror":
            return state.update_config(mirror=bool(payload.get("value", not state.get_config()["mirror"])))
        if action == "snapshot":
            snap = state.capture_snapshot()
            return {"ok": True, "path": str(snap)}
        if action == "reset":
            return state.reset_config()
        if action == "toggle_on_air":
            return {"ok": True, "on_air": state.toggle_on_air()}
        if action == "set_on_air":
            val = bool(payload.get("value", True))
            state.set_on_air(val)
            return {"ok": True, "on_air": state.on_air}
        if action == "toggle_mute":
            return {"ok": True, "muted": state.audio_engine.toggle_mute()}
        if action == "torch":
            return {"ok": state.toggle_torch(), "torch": state.get_config().get("torch", False)}
        if action == "flip":
            return {"ok": state.flip_camera()}
        if action == "zoom":
            z = float(payload.get("value", 1.0))
            return {"ok": state.set_hardware_zoom(z), "zoom": z}
        if action == "iso":
            val = int(payload.get("value", -1))
            return {"ok": state.set_hardware_iso(val), "iso": val}
        if action == "wb":
            val = int(payload.get("value", -1))
            return {"ok": state.set_hardware_wb(val), "wb": val}
        if action == "lens":
            val = int(payload.get("value", 0))
            return {"ok": state.set_camera_lens(val), "lens": val}
        return {"ok": False, "error": f"Accion desconocida: {action}"}

    @app.post("/api/torch")
    async def api_torch() -> dict[str, Any]:
        return {"ok": state.toggle_torch(), "torch": state.get_config().get("torch", False)}

    @app.post("/api/flip")
    async def api_flip() -> dict[str, Any]:
        return {"ok": state.flip_camera()}

    @app.post("/api/zoom")
    async def api_zoom(req: Request) -> dict[str, Any]:
        payload = await req.json()
        z = float(payload.get("zoom", 1.0))
        return {"ok": state.set_hardware_zoom(z), "zoom": z}

    @app.post("/api/iso")
    async def api_iso(req: Request) -> dict[str, Any]:
        payload = await req.json()
        iso = int(payload.get("iso", -1))
        return {"ok": state.set_hardware_iso(iso), "iso": iso}

    @app.post("/api/wb")
    async def api_wb(req: Request) -> dict[str, Any]:
        payload = await req.json()
        wb = int(payload.get("wb", -1))
        return {"ok": state.set_hardware_wb(wb), "wb": wb}

    @app.post("/api/lens")
    async def api_lens(req: Request) -> dict[str, Any]:
        payload = await req.json()
        lens = int(payload.get("lens", 0))
        return {"ok": state.set_camera_lens(lens), "lens": lens}

    @app.post("/api/exposure")
    async def api_exposure(req: Request) -> dict[str, Any]:
        payload = await req.json()
        shutter = float(payload.get("shutter", -1.0))
        return {"ok": state.set_hardware_exposure(shutter), "shutter": shutter}

    @app.post("/api/shutter_180")
    async def api_shutter_180(req: Request) -> dict[str, Any]:
        payload = await req.json()
        enabled = bool(payload.get("enabled", False))
        return {"ok": state.set_shutter_180(enabled), "enabled": enabled}

    @app.post("/api/exposure_bias")
    async def api_exposure_bias(req: Request) -> dict[str, Any]:
        payload = await req.json()
        ev = float(payload.get("ev", 0.0))
        return {"ok": state.set_hardware_exposure_bias(ev), "ev": ev}

    @app.post("/api/af_lock")
    async def api_af_lock(req: Request) -> dict[str, Any]:
        payload = await req.json()
        locked = bool(payload.get("locked", False))
        return {"ok": state.set_hardware_af_lock(locked), "locked": locked}

    @app.post("/api/record/start")
    async def api_record_start(req: Request) -> dict[str, Any]:
        try:
            payload = await req.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        return state.start_cinema_recording(
            codec=payload.get("codec"),
            bitrate_mbps=int(payload["bitrate_mbps"]) if "bitrate_mbps" in payload and payload["bitrate_mbps"] is not None else None,
            container=payload.get("container"),
        )

    @app.post("/api/record/stop")
    async def api_record_stop() -> dict[str, Any]:
        return state.stop_cinema_recording()

    @app.get("/api/record/status")
    async def api_record_status() -> dict[str, Any]:
        return state.recording_status()

    @app.get("/api/luts")
    async def api_luts() -> dict[str, Any]:
        return {"luts": list_available_luts(ROOT_DIR / "luts")}

    @app.get("/api/tally")
    async def api_get_tally() -> dict[str, Any]:
        return {"on_air": state.on_air}

    @app.post("/api/tally")
    async def api_post_tally(req: Request) -> dict[str, Any]:
        payload = await req.json()
        val = payload.get("on_air", not state.on_air)
        state.set_on_air(bool(val))
        return {"ok": True, "on_air": state.on_air}

    @app.get("/api/audio/status")
    async def api_audio_status() -> dict[str, Any]:
        return state.audio_engine.get_stats()

    @app.get("/audio.wav")
    async def stream_audio_wav() -> StreamingResponse:
        def gen() -> Any:
            yield build_streaming_wav_header(48000, 2, 16)
            silence_chunk = b"\x00" * (48000 * 2 * 2 // 20)
            while True:
                chunk = state.audio_engine.get_chunk(timeout=0.05)
                yield chunk if chunk else silence_chunk

        return StreamingResponse(gen(), media_type="audio/wav")

    @app.get("/stream.mjpg")
    async def stream_mjpg() -> StreamingResponse:
        def gen() -> Any:
            last_seq = -1
            while True:
                frame, last_seq = state.wait_next_jpeg(last_seq, timeout=0.5)
                if frame:
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                        + frame
                        + b"\r\n"
                    )

        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")

    return app

def _extract_video_annexb(payload: bytes) -> bytes:
    if len(payload) >= 8 and payload[4:8] == b"\x00\x00\x00\x01":
        return payload[4:]
    idx4 = payload.find(b"\x00\x00\x00\x01", 0, min(len(payload), 24))
    if idx4 >= 0:
        return payload[idx4:]
    idx3 = payload.find(b"\x00\x00\x01", 0, min(len(payload), 24))
    if idx3 >= 0:
        return payload[idx3:]
    return payload[4:] if len(payload) > 4 else payload

def _decode_capabilities_0x0a(body: bytes) -> list[tuple[int, int, float]]:
    if len(body) < 8:
        return []
    count = struct.unpack("<I", body[4:8])[0]
    modes: list[tuple[int, int, float]] = []
    off = 8
    for _ in range(min(count, 32)):
        if off + 12 > len(body):
            break
        w, h, fps_f = struct.unpack("<IIf", body[off : off + 12])
        if 160 <= w <= 7680 and 120 <= h <= 7680:
            modes.append((w, h, fps_f))
        off += 12
    return modes

def _send_usb_handshake_and_format(
    state: FrameRelayState,
    codec_id: int,
    width: int,
    height: int,
    fps: int,
    include_client_info: bool,
) -> None:
    buf = bytearray()
    if include_client_info:
        buf.extend(struct.pack("<III", CMD_CLIENT_INFO, 0, 0))
    buf.extend(struct.pack("<IIIIIf", CMD_SET_FORMAT, 1, codec_id, width, height, float(fps)))
    buf.extend(struct.pack("<IIII", CMD_ACTIVE_CFG, 0, 0, 2))
    state.send_usb_packet(bytes(buf))

_LAST_RESTART_AT = 0.0
_RESTART_MIN_INTERVAL = 180.0

async def _remount_developer_image(serial: str) -> None:
    ld = await create_using_usbmux(serial=serial)
    try:
        try:
            await auto_mount(ld)
            LOG.info("DDI verificado/montado")
            return
        except AlreadyMountedError:
            pass
        except Exception as mount_exc:
            LOG.debug("DDI mount directo aviso (%s); intentando refrescar", mount_exc)
        try:
            await DeveloperDiskImageMounter(ld).umount()
            LOG.info("DDI desmontado para refrescar los servicios DVT")
        except Exception as exc:
            LOG.debug("No se pudo desmontar el DDI (continuo): %s", exc)
        await auto_mount(ld)
        LOG.info("DDI remontado")
    finally:
        try:
            await ld.close()
        except Exception:
            pass

async def _resolve_installed_camera_bundle(serial: str, timeout: float = 2.5) -> str:
    ld = None
    try:
        async with asyncio.timeout(timeout):
            ld = await create_using_usbmux(serial=serial)
            apps = await InstallationProxyService(ld).get_apps(
                application_type="User",
                bundle_identifiers=list(USB_CAM_BUNDLE_CANDIDATES),
            )
            for candidate in USB_CAM_BUNDLE_CANDIDATES:
                if candidate in apps:
                    LOG.info("Bundle de camara iOS seleccionado: %s", candidate)
                    return candidate
    except Exception as exc:
        LOG.debug("Resolucion dual-bundle fallback a iriun.usb.webcam (%s)", exc)
    finally:
        if ld is not None:
            try:
                await ld.close()
            except Exception:
                pass
    return "iriun.usb.webcam"

async def _launch_camera_app(serial: str, bundle_id: str, timeout: float = 8.0) -> bool:
    t_start = time.perf_counter()
    ld_dvt = None
    try:
        async with asyncio.timeout(timeout):
            ld_dvt = await create_using_usbmux(serial=serial)
            async with DvtProvider(ld_dvt) as dvt:
                async with ProcessControl(dvt) as pc:
                    pid = await pc.launch(bundle_id, kill_existing=False)
                    if pid:
                        try:
                            await asyncio.wait_for(pc.disable_memory_limit_for_pid(pid), timeout=1.5)
                        except Exception:
                            pass
        LOG.info("DVT launch de %s correcto en %.2f s", bundle_id, time.perf_counter() - t_start)
        return True
    except Exception as exc:
        LOG.warning("DVT launch fallo tras %.2f s: %s", time.perf_counter() - t_start, exc)
        return False
    finally:
        if ld_dvt is not None:
            try:
                await ld_dvt.close()
            except Exception:
                pass

async def _wait_camera_port(target: Any, timeout: float) -> Optional[tuple[Any, socket.socket, int]]:
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        for port in USB_CAM_PORTS:
            mux = await usbmux.create_mux()
            try:
                sock = await mux.connect(target, port)
                sock.setblocking(True)
                sock.settimeout(0.35)
                return mux, sock, port
            except Exception:
                await mux.close()
        await asyncio.sleep(0.2)
    return None

async def _restart_and_wait(serial: str, timeout: float = 120.0) -> bool:
    global _LAST_RESTART_AT
    now = time.monotonic()
    if now - _LAST_RESTART_AT < _RESTART_MIN_INTERVAL:
        LOG.info("Reinicio omitido: ya se reinicio el iPhone hace %.0f s", now - _LAST_RESTART_AT)
        return False
    _LAST_RESTART_AT = now
    ld = None
    try:
        ld = await create_using_usbmux(serial=serial)
        async with DiagnosticsService(ld) as diag:
            await diag.restart()
        LOG.info("Reinicio del iPhone solicitado; esperando reconexion USB...")
    except Exception as exc:
        LOG.warning("No se pudo reiniciar el iPhone: %s", exc)
        return False
    finally:
        if ld is not None:
            try:
                await ld.close()
            except Exception:
                pass
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        await asyncio.sleep(1.0)
        ld_chk = None
        try:
            async with asyncio.timeout(6.0):
                ld_chk = await create_using_usbmux(serial=serial)
            LOG.info("iPhone reconectado tras el reinicio")
            return True
        except Exception:
            continue
        finally:
            if ld_chk is not None:
                try:
                    await ld_chk.close()
                except Exception:
                    pass
    LOG.warning("El iPhone no reconecto en %.0f s tras el reinicio", timeout)
    return False

_LAST_CRASH_PULL_AT = 0.0
_CRASH_PULL_MIN_INTERVAL = 60.0

async def _capture_ios_crash_reports(serial: str) -> None:
    from pymobiledevice3.services.crash_reports import CrashReportsManager

    out_dir = LOG_DIR / "ios_crash" / datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    mgr = None
    try:
        ld = await asyncio.wait_for(create_using_usbmux(serial=serial), timeout=6.0)
        mgr = CrashReportsManager(ld)
        names = await asyncio.wait_for(mgr.ls("/", depth=1), timeout=15.0)
        wanted = [n for n in names if any(k in n.lower() for k in ("iriun", "jetsam", "thermal", "memory"))]
        LOG.info("Crash logs iOS: %s entradas, %s relevantes (%s)", len(names), len(wanted), ", ".join(wanted[:6]))
        await asyncio.wait_for(
            mgr.pull(str(out_dir), "/", erase=False, match=r"(?i)(iriun|jetsam|thermal|memory)", progress_bar=False),
            timeout=40.0,
        )
        LOG.info("Crash logs iOS guardados en %s", out_dir)
    except Exception as exc:
        LOG.info("Crash logs iOS no disponibles: %s", exc)
    finally:
        if mgr is not None:
            try:
                await mgr.aclose()
            except Exception:
                pass

def _spawn_crash_capture(serial: str) -> None:
    global _LAST_CRASH_PULL_AT
    now = time.monotonic()
    if now - _LAST_CRASH_PULL_AT < _CRASH_PULL_MIN_INTERVAL:
        return
    _LAST_CRASH_PULL_AT = now

    def _runner() -> None:
        try:
            asyncio.run(_capture_ios_crash_reports(serial))
        except Exception as exc:
            LOG.debug("Captura de crash logs fallo: %s", exc)

    threading.Thread(target=_runner, name="ios-crash-capture", daemon=True).start()

async def try_connect_usb_device(
    udid: Optional[str], state: Optional[FrameRelayState] = None
) -> tuple[Any, socket.socket, int, str, str]:
    devices = await usbmux.list_devices()
    usb_devices = [d for d in devices if d.is_usb] or devices
    if not usb_devices:
        raise RuntimeError("No hay ningun iPhone conectado por USB. Conecta el cable Lightning a la PC.")

    target = next((d for d in usb_devices if udid and d.matches_udid(udid)), usb_devices[0])

    for _ in range(2):
        for port in USB_CAM_PORTS:
            mux = await usbmux.create_mux()
            try:
                sock = await mux.connect(target, port)
                sock.setblocking(True)
                sock.settimeout(0.35)
                return mux, sock, port, target.serial, "direct"
            except Exception:
                await mux.close()
        await asyncio.sleep(0.08)

    ld = None
    try:
        for attempt in range(1, 4):
            try:
                ld = await asyncio.wait_for(create_using_usbmux(serial=target.serial), timeout=2.5)
                break
            except Exception as exc:
                if attempt == 3:
                    raise RuntimeError("iPhone dormido: reintentando despertarlo y abrir la camara automaticamente...") from exc
                await asyncio.sleep(0.2)

        if not ld.paired:
            raise RuntimeError("Toca 'Confiar en este ordenador' en la pantalla del iPhone")

        ddi_ok = True
        try:
            await auto_mount(ld)
        except AlreadyMountedError:
            pass
        except Exception as exc:
            ddi_ok = False
            LOG.warning("DDI no disponible (%s); se omite la recuperacion por reinicio", exc)
    finally:
        if ld is not None:
            try:
                await ld.close()
            except Exception:
                pass

    bundle_id = await _resolve_installed_camera_bundle(target.serial)
    if state is not None:
        state.active_bundle_id = bundle_id
    launched = await _launch_camera_app(target.serial, bundle_id, timeout=8.0)

    if not launched:
        if state is not None:
            state.set_status("Despertando iPhone y reintentando abrir camara...")
        ld_pulse = None
        try:
            ld_pulse = await asyncio.wait_for(create_using_usbmux(serial=target.serial), timeout=2.5)
            async with NotificationProxyService(ld_pulse) as np:
                await np.notify_post("com.apple.springboard.hasBlankedScreen")
                await np.notify_post("com.apple.springboard.displayStatus")
        except Exception:
            pass
        finally:
            if ld_pulse is not None:
                try:
                    await ld_pulse.close()
                except Exception:
                    pass
        await asyncio.sleep(0.35)
        launched = await _launch_camera_app(target.serial, bundle_id, timeout=8.0)

    if not launched:
        try:
            await _remount_developer_image(target.serial)
        except Exception as exc:
            LOG.warning("No se pudo remontar el DDI: %s", exc)
        launched = await _launch_camera_app(target.serial, bundle_id, timeout=8.0)

    if not launched and ddi_ok and (state is None or bool(state.cfg.get("auto_wake_restart", False))):
        LOG.warning("DVT sin respuesta; reiniciando el iPhone para despertarlo")
        if state is not None:
            state.set_status("iPhone sin respuesta. Reiniciando para despertarlo...")
        if await _restart_and_wait(target.serial):
            ld_after = None
            try:
                ld_after = await asyncio.wait_for(create_using_usbmux(serial=target.serial), timeout=4.0)
                await auto_mount(ld_after)
            except Exception:
                pass
            finally:
                if ld_after is not None:
                    try:
                        await ld_after.close()
                    except Exception:
                        pass
            launched = await _launch_camera_app(target.serial, bundle_id, timeout=12.0)

    if launched:
        if state is not None:
            state.set_status("Abriendo camara en el iPhone...")
        found = await _wait_camera_port(target, 8.0)
        if found is not None:
            mux, sock, port = found
            return mux, sock, port, target.serial, "launched"
        LOG.warning("La app se lanzo pero el puerto %s no abrio", USB_CAM_PORTS)

    for port in USB_CAM_PORTS:
        mux = await usbmux.create_mux()
        try:
            sock = await mux.connect(target, port)
            sock.setblocking(True)
            sock.settimeout(0.35)
            return mux, sock, port, target.serial, "launched"
        except Exception:
            await mux.close()
    raise RuntimeError("No se pudo abrir la camara en el iPhone: revisa el cable USB y que la app Iriun siga instalada")

def _is_annexb_keyframe(codec_name: str, data: bytes) -> bool:
    limit = min(len(data), 96)
    i = 0
    while i + 4 < limit:
        if data[i : i + 3] == b"\x00\x00\x01":
            hdr = data[i + 3]
            if codec_name == "hevc":
                if ((hdr >> 1) & 0x3F) in (19, 20, 32, 33):
                    return True
            else:
                if (hdr & 0x1F) in (5, 7):
                    return True
            i += 4
        else:
            i += 1
    return False

def _create_low_latency_decoder(codec_name: str) -> av.CodecContext:
    hwaccel_obj = None
    for hw in ("cuda", "d3d11va", "dxva2"):
        try:
            hwaccel_obj = av.codec.hwaccel.HWAccel(hw, allow_software_fallback=True)
            LOG.info("Aceleracion GPU activada para %s: %s", codec_name, hw)
            break
        except Exception:
            hwaccel_obj = None

    if hwaccel_obj is not None:
        try:
            ctx = av.CodecContext.create(codec_name, "r", hwaccel=hwaccel_obj)
        except Exception as exc:
            LOG.warning("Fallback a software decoder para %s: %s", codec_name, exc)
            ctx = av.CodecContext.create(codec_name, "r")
    else:
        ctx = av.CodecContext.create(codec_name, "r")

    ctx.thread_type = "SLICE"
    ctx.thread_count = 4
    return ctx

def run_usb_hotplug_thread(udid: Optional[str], state: FrameRelayState, stop_event: threading.Event) -> None:
    last_log_msg = ""
    power_stop = threading.Event()
    power_thread: Optional[threading.Thread] = None
    active_power_serial = ""

    def _set_win32_thread_priority(level: int = 1) -> None:
        if sys.platform == "win32":
            try:
                ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), level)
            except Exception:
                pass

    def _set_win32_stream_power(active: bool) -> None:
        if sys.platform != "win32":
            return
        try:
            # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            flags = 0x80000001 if active else 0x80000000
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
        except Exception:
            pass
        try:
            winmm = ctypes.windll.winmm
            if active:
                winmm.timeBeginPeriod(1)
            else:
                winmm.timeEndPeriod(1)
        except Exception:
            pass

    _set_win32_thread_priority(1)

    def _power_assertion_worker(dev_serial: str) -> None:
        RENEW_EVERY_S = 120.0

        async def _run_pa():
            logged_once = False
            while not power_stop.is_set() and not stop_event.is_set():
                ld_sys = None
                ld_disp = None
                try:
                    ld_sys = await asyncio.wait_for(create_using_usbmux(serial=dev_serial), timeout=4.0)
                    pa_sys = PowerAssertionService(ld_sys)
                    async with pa_sys.create_power_assertion(
                        "PreventUserIdleSystemSleep",
                        "iPhoneCam System KeepAwake",
                        timeout=300.0,
                        details="Prevent iOS system sleep during camera stream",
                    ):
                        if not logged_once:
                            LOG.info("PowerAssertion 'PreventUserIdleSystemSleep' activa para %s (renovacion 120s)", dev_serial)
                        try:
                            ld_disp = await asyncio.wait_for(create_using_usbmux(serial=dev_serial), timeout=4.0)
                            pa_disp = PowerAssertionService(ld_disp)
                            async with pa_disp.create_power_assertion(
                                "PreventUserIdleDisplaySleep",
                                "iPhoneCam Display KeepAwake",
                                timeout=300.0,
                                details="Prevent iOS display sleep during camera stream",
                            ):
                                if not logged_once:
                                    LOG.info("PowerAssertion 'PreventUserIdleDisplaySleep' activa para %s (renovacion 120s)", dev_serial)
                                    logged_once = True
                                elapsed = 0.0
                                while elapsed < RENEW_EVERY_S and not power_stop.is_set() and not stop_event.is_set():
                                    await asyncio.sleep(0.5)
                                    elapsed += 0.5
                        except Exception as disp_err:
                            LOG.debug("PreventUserIdleDisplaySleep aviso: %s", disp_err)
                            elapsed = 0.0
                            while elapsed < RENEW_EVERY_S and not power_stop.is_set() and not stop_event.is_set():
                                await asyncio.sleep(0.5)
                                elapsed += 0.5
                except Exception as pa_err:
                    LOG.debug("PowerAssertion reintento: %s", pa_err)
                    for _ in range(4):
                        if power_stop.is_set() or stop_event.is_set():
                            break
                        await asyncio.sleep(0.5)
                finally:
                    for _ld in (ld_disp, ld_sys):
                        if _ld is not None:
                            try:
                                await _ld.close()
                            except Exception:
                                pass

        try:
            asyncio.run(_run_pa())
        except Exception:
            pass

    def _ensure_power_assertion(dev_serial: str) -> None:
        nonlocal power_thread, active_power_serial
        if power_thread is not None and power_thread.is_alive() and active_power_serial == dev_serial:
            return
        if power_thread is not None and power_thread.is_alive():
            power_stop.set()
            power_thread.join(timeout=1.5)
            power_stop.clear()
        active_power_serial = dev_serial
        power_thread = threading.Thread(
            target=_power_assertion_worker, args=(dev_serial,), name="usb-power-assertion", daemon=True
        )
        power_thread.start()

    # ------------------------------------------------------------------ #
    # DVT display keep-awake: pulsa pc.launch cada 20 s (<30s Auto-Lock), #
    # recicla la sesion DVT cada ~6 min y desactiva limite Jetsam del PID #
    # ------------------------------------------------------------------ #
    keepawake_stop = threading.Event()
    keepawake_thread: Optional[threading.Thread] = None
    active_keepawake_serial = ""

    def _dvt_keepawake_worker(dev_serial: str) -> None:
        INTERVAL_S = 20.0
        RECYCLE_PULSES = 18

        async def _loop() -> None:
            last_unthrottled_pid: Optional[int] = None
            while not keepawake_stop.is_set() and not stop_event.is_set():
                bundle_id = getattr(state, "active_bundle_id", "iriun.usb.webcam") or "iriun.usb.webcam"
                ld = None
                try:
                    ld = await asyncio.wait_for(create_using_usbmux(serial=dev_serial), timeout=5.0)
                    async with DvtProvider(ld) as dvt:
                        async with ProcessControl(dvt) as pc:
                            LOG.debug("DVT keep-awake activo para %s (%s)", dev_serial, bundle_id)
                            pulses = 0
                            while pulses < RECYCLE_PULSES and not keepawake_stop.is_set() and not stop_event.is_set():
                                try:
                                    pid = await asyncio.wait_for(pc.launch(bundle_id, kill_existing=False), timeout=4.0)
                                    if pid and pid != last_unthrottled_pid:
                                        last_unthrottled_pid = pid
                                        try:
                                            await asyncio.wait_for(pc.disable_memory_limit_for_pid(pid), timeout=1.5)
                                        except Exception:
                                            pass
                                    LOG.debug("DVT keep-awake pulse %s enviado a %s (pid=%s)", pulses + 1, bundle_id, pid)
                                    pulses += 1
                                except Exception as pulse_exc:
                                    LOG.debug("DVT keep-awake pulse fallo: %s", pulse_exc)
                                    break  # re-abre la sesion DVT
                                for _ in range(int(INTERVAL_S / 0.5)):
                                    if keepawake_stop.is_set() or stop_event.is_set():
                                        break
                                    await asyncio.sleep(0.5)
                except Exception as exc:
                    LOG.debug("DVT keep-awake reintento: %s", exc)
                    for _ in range(6):  # 3 s de espera antes de reintentar
                        if keepawake_stop.is_set() or stop_event.is_set():
                            break
                        await asyncio.sleep(0.5)
                finally:
                    if ld is not None:
                        try:
                            await ld.close()
                        except Exception:
                            pass

        try:
            asyncio.run(_loop())
        except Exception:
            pass

    def _ensure_display_keepawake(dev_serial: str) -> None:
        nonlocal keepawake_thread, active_keepawake_serial
        if keepawake_thread is not None and keepawake_thread.is_alive() and active_keepawake_serial == dev_serial:
            return
        if keepawake_thread is not None and keepawake_thread.is_alive():
            keepawake_stop.set()
            keepawake_thread.join(timeout=2.0)
            keepawake_stop.clear()
        active_keepawake_serial = dev_serial
        keepawake_thread = threading.Thread(
            target=_dvt_keepawake_worker, args=(dev_serial,), name="dvt-display-keepawake", daemon=True
        )
        keepawake_thread.start()
        LOG.info("DVT display keep-awake iniciado (intervalo=20 s, reciclado cada 6 min) para %s", dev_serial)

    fail_streak = 0
    try:
        while not stop_event.is_set():
            sock: Optional[socket.socket] = None
            mux: Any = None
            stream_active = [False]
            session_stop = threading.Event()
            pkt_queue: deque[tuple[int, str, bytes]] = deque(maxlen=24)
            pkt_cond = threading.Condition()
            decode_thread: Optional[threading.Thread] = None

            def _decode_worker() -> None:
                local_epoch = -1
                local_codec = ""
                codec_ctx: Optional[av.CodecContext] = None
                av_err = getattr(av, "FFmpegError", Exception)
                while not session_stop.is_set() and not stop_event.is_set():
                    item: Optional[tuple[int, str, bytes]] = None
                    with pkt_cond:
                        while not pkt_queue and not session_stop.is_set() and not stop_event.is_set():
                            pkt_cond.wait(timeout=0.25)
                        if session_stop.is_set() or stop_event.is_set():
                            break
                        if pkt_queue:
                            item = pkt_queue.popleft()
                    if item is None:
                        continue
                    ep, cname, nal = item
                    if codec_ctx is None or ep != local_epoch or cname != local_codec:
                        local_epoch = ep
                        local_codec = cname
                        codec_ctx = _create_low_latency_decoder(local_codec)
                    try:
                        packets = codec_ctx.parse(nal)
                        for pkt in packets:
                            for frame in codec_ctx.decode(pkt):
                                stream_active[0] = True
                                state.ingest_video_frame(frame, source_label=f"USB-{local_codec.upper()}")
                    except (av_err, ValueError):
                        continue

            if state.usb_force_reconnect_event.is_set():
                state.usb_force_reconnect_event.clear()
                state.usb_reconnect_trigger.clear()
                LOG.info("Iniciando ciclo de reconexion USB manual...")

            def _decode_worker_promoted() -> None:
                _set_win32_thread_priority(1)
                _decode_worker()

            try:
                mux, sock, port, serial, how = asyncio.run(try_connect_usb_device(udid, state))
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                except OSError:
                    pass
                sock.settimeout(0.15)
                state.set_usb_socket(sock)
                state.usb_reconfigure_event.clear()
                state.usb_force_reconnect_event.clear()
                state.usb_reconnect_trigger.clear()
                LOG.info("USB iPhone conectado (%s:%s, %s)", serial, port, how)
                fail_streak = 0
                state.active_serial = serial
                state.set_status(f"Conectado USB ({serial[:8]}...:{port}), iniciando video...")

                _set_win32_stream_power(True)
                _ensure_power_assertion(serial)
                _ensure_display_keepawake(serial)

                decode_thread = threading.Thread(target=_decode_worker_promoted, name="usb-video-decode", daemon=True)
                decode_thread.start()

                active_codec = state.codec_name
                decode_epoch = 0
                _send_usb_handshake_and_format(
                    state,
                    2 if active_codec == "hevc" else 1,
                    state.target_width,
                    state.target_height,
                    state.target_fps,
                    include_client_info=True,
                )
                handshake_sent = True
                connect_ts = time.monotonic()
                last_ka = connect_ts
                last_rx_at = connect_ts
                tx_fail_streak = 0
                seen_unknown_ops: set[int] = set()
                rx_buf = bytearray()

                while not stop_event.is_set():
                    if state.usb_force_reconnect_event.is_set():
                        state.usb_force_reconnect_event.clear()
                        LOG.info("Reconexion USB solicitada por usuario")
                        break

                    now = time.monotonic()

                    if (now - last_ka) >= 1.5:
                        if state.send_usb_packet(struct.pack("<I", CMD_KEEPALIVE_PING)):
                            tx_fail_streak = 0
                        else:
                            tx_fail_streak += 1
                            if tx_fail_streak >= 2:
                                LOG.warning("Fallo consecutivo enviando keepalive USB; reconectando...")
                                break
                        last_ka = now

                    if (now - last_rx_at) > 8.0:
                        LOG.warning(
                            "Sin paquetes USB desde iPhone hace %.1f s (stalled); reconectando... | temp=%s C estado=%s",
                            now - last_rx_at,
                            state.thermal_celsius,
                            state.thermal_state,
                        )
                        break

                    if state.usb_reconfigure_event.is_set():
                        state.usb_reconfigure_event.clear()
                        new_codec = state.codec_name
                        new_cid = 2 if new_codec == "hevc" else 1
                        _send_usb_handshake_and_format(
                            state,
                            new_cid,
                            state.target_width,
                            state.target_height,
                            state.target_fps,
                            include_client_info=False,
                        )
                        active_codec = new_codec
                        decode_epoch += 1
                        with pkt_cond:
                            pkt_queue.clear()
                        last_ka = time.monotonic()

                    chunk: Optional[bytes] = None
                    try:
                        chunk = sock.recv(131072)
                    except (socket.timeout, TimeoutError, BlockingIOError):
                        chunk = None

                    if chunk is not None and len(chunk) == 0:
                        LOG.warning(
                            "Socket USB cerrado por el iPhone (EOF) tras %.0f s de sesion | temp=%s C estado=%s bateria=%s%%",
                            time.monotonic() - connect_ts,
                            state.thermal_celsius,
                            state.thermal_state,
                            state.battery_level,
                        )
                        _spawn_crash_capture(serial)
                        break

                    if not chunk:
                        continue

                    last_rx_at = time.monotonic()
                    rx_buf.extend(chunk)
                    while len(rx_buf) >= 4:
                        hdr = struct.unpack_from("<I", rx_buf, 0)[0]
                        opcode = (hdr >> 24) & 0xFF
                        pkt_len = hdr & 0x00FFFFFF
                        if pkt_len < 4 or pkt_len > 4_000_000:
                            raise RuntimeError(f"Paquete USB invalido op=0x{opcode:02x} len={pkt_len}")
                        if len(rx_buf) < pkt_len:
                            break

                        body = bytes(rx_buf[4:pkt_len])
                        del rx_buf[:pkt_len]

                        if opcode == OPCODE_CAPS:
                            modes = _decode_capabilities_0x0a(body)
                            state.set_usb_modes(modes)
                            new_codec = state.codec_name
                            new_cid = 2 if new_codec == "hevc" else 1
                            _send_usb_handshake_and_format(
                                state,
                                new_cid,
                                state.target_width,
                                state.target_height,
                                state.target_fps,
                                include_client_info=True,
                            )
                            active_codec = new_codec
                            decode_epoch += 1
                            handshake_sent = True
                            last_ka = time.monotonic()
                            LOG.info("Handshake 0x0a recibido (%s modos: %s) -> stream %sx%s@%s %s", len(modes), modes, state.target_width, state.target_height, state.target_fps, new_codec)
                        elif opcode == OPCODE_PING:
                            state.send_usb_packet(struct.pack("<I", CMD_KEEPALIVE_PONG))
                            last_ka = time.monotonic()
                        elif opcode == OPCODE_CLOCK:
                            ts_bytes = body[:8] if len(body) >= 8 else b"\x00" * 8
                            state.send_usb_packet(struct.pack("<I", CMD_CLOCK_SYNC) + ts_bytes + struct.pack("<I", 0))
                            last_ka = time.monotonic()
                        elif opcode == OPCODE_DISCONNECT:
                            LOG.warning("iPhone envio opcode de desconexion 0x02")
                            break
                        elif opcode == OPCODE_VIDEO:
                            nal_bytes = _extract_video_annexb(body)
                            with pkt_cond:
                                if len(pkt_queue) >= 3 and _is_annexb_keyframe(active_codec, nal_bytes):
                                    pkt_queue.clear()
                                pkt_queue.append((decode_epoch, active_codec, nal_bytes))
                                pkt_cond.notify()
                        elif opcode == OPCODE_AUDIO:
                            try:
                                audio_payload = body[4:] if len(body) > 4 else body
                                state.audio_engine.ingest_encoded_or_raw(audio_payload)
                            except Exception as a_err:
                                LOG.debug("Audio ingest error: %s", a_err)
                        elif opcode not in (OPCODE_INFO, 0x0D) and opcode not in seen_unknown_ops:
                            seen_unknown_ops.add(opcode)
                            LOG.info("Opcode USB de control recibido op=0x%02x len=%s", opcode, pkt_len)

                last_log_msg = ""
                if not stop_event.is_set():
                    state.reset_waiting("iPhone USB desconectado, reconectando enlace...", count_disconnect=stream_active[0])
                    state.usb_reconnect_trigger.wait(timeout=0.6)
                    state.usb_reconnect_trigger.clear()
            except Exception as exc:
                msg = str(exc) or exc.__class__.__name__
                if (
                    "Connection was terminated abruptly" in msg
                    or "ConnectionTerminatedError" in msg
                    or "TimeoutError" in msg
                    or "pantalla" in msg
                ):
                    msg = "iPhone dormido: reintentando despertarlo y abrir la camara automaticamente..."
                if msg != last_log_msg:
                    LOG.info("Estado USB: %s", msg)
                    last_log_msg = msg
                state.reset_waiting(msg, count_disconnect=stream_active[0])
                fail_streak += 1
                if not stop_event.is_set():
                    state.usb_reconnect_trigger.wait(timeout=min(0.35 * (2 ** min(fail_streak, 4)), 4.0))
                    state.usb_reconnect_trigger.clear()
            finally:
                session_stop.set()
                _set_win32_stream_power(False)
                with pkt_cond:
                    pkt_cond.notify_all()
                if decode_thread is not None:
                    decode_thread.join(timeout=1.5)
                state.set_usb_socket(None)
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
                if mux is not None:
                    try:
                        asyncio.run(mux.close())
                    except Exception:
                        pass
    finally:
        _set_win32_stream_power(False)
        power_stop.set()
        if power_thread is not None and power_thread.is_alive():
            power_thread.join(timeout=1.5)
        keepawake_stop.set()
        if keepawake_thread is not None and keepawake_thread.is_alive():
            keepawake_thread.join(timeout=2.0)

def run_telemetry_worker(
    udid: Optional[str],
    state: FrameRelayState,
    stop_event: threading.Event,
    interval_s: float = 10.0,
) -> None:
    async def _poll_loop() -> None:
        gov: dict[str, Any] = {"stage": 0, "cool_since": None, "last_log": 0.0}
        WARM_C = 38.5
        HOT_C = 41.0
        CRIT_C = 43.0
        COOL_C = 36.0
        COOL_HOLD_S = 90.0
        while not stop_event.is_set():
            ld = None
            try:
                devices = await usbmux.list_devices()
                usb_devs = [d for d in devices if d.is_usb] or devices
                if not usb_devs:
                    state.set_telemetry(None, False, False, None, "desconectado")
                    slept = 0.0
                    while slept < 4.0 and not stop_event.is_set():
                        await asyncio.sleep(0.5)
                        slept += 0.5
                    continue

                target = next((d for d in usb_devs if udid and d.matches_udid(udid)), usb_devs[0])
                try:
                    ld = await asyncio.wait_for(create_using_usbmux(serial=target.serial), timeout=2.5)
                except Exception:
                    state.set_telemetry(None, False, False, None, "bloqueado")
                    slept = 0.0
                    while slept < 4.0 and not stop_event.is_set():
                        await asyncio.sleep(0.5)
                        slept += 0.5
                    continue

                if not ld.paired:
                    state.set_telemetry(None, False, False, None, "no_confiado")
                    slept = 0.0
                    while slept < 4.0 and not stop_event.is_set():
                        await asyncio.sleep(0.5)
                        slept += 0.5
                    continue

                level = None
                charging = False
                external = False
                try:
                    batt = await ld.get_value(domain="com.apple.mobile.battery")
                    if isinstance(batt, dict):
                        level = batt.get("BatteryCurrentCapacity")
                        charging = bool(batt.get("BatteryIsCharging", False))
                        external = bool(batt.get("ExternalConnected", False))
                except Exception:
                    pass

                temp_c = None
                thermal_state = "nominal"
                try:
                    diag = DiagnosticsService(ld)
                    diag_batt = await diag.get_battery()
                    raw_temp = diag_batt.get("Temperature")
                    if raw_temp is not None and isinstance(raw_temp, (int, float)):
                        temp_c = round(float(raw_temp) / 100.0, 1)
                        if temp_c >= HOT_C:
                            thermal_state = "hot"
                        elif temp_c >= 38.0:
                            thermal_state = "warm"
                        else:
                            thermal_state = "nominal"
                except Exception:
                    pass

                state.set_telemetry(level, charging, external, temp_c, thermal_state)

                now_m = time.monotonic()
                if now_m - gov["last_log"] >= (30.0 if thermal_state != "nominal" else 60.0):
                    gov["last_log"] = now_m
                    LOG.info(
                        "Telemetria iPhone: bateria=%s%% carga=%s temp=%s C estado=%s stream=%sx%s@%s",
                        level,
                        charging,
                        temp_c,
                        thermal_state,
                        state.target_width,
                        state.target_height,
                        state.target_fps,
                    )

                if temp_c is not None:
                    base = state.get_base_config()
                    bw = int(base["width"])
                    bh = int(base["height"])
                    bfps = int(base["fps"])
                    desired_stage = gov["stage"]
                    if temp_c >= CRIT_C:
                        desired_stage = 3
                        gov["cool_since"] = None
                    elif temp_c >= HOT_C:
                        desired_stage = max(gov["stage"], 2)
                        gov["cool_since"] = None
                    elif temp_c >= WARM_C:
                        desired_stage = max(gov["stage"], 1)
                        gov["cool_since"] = None
                    elif temp_c <= COOL_C and gov["stage"] > 0:
                        if gov["cool_since"] is None:
                            gov["cool_since"] = now_m
                        elif now_m - gov["cool_since"] >= COOL_HOLD_S:
                            desired_stage = 0
                            gov["cool_since"] = None
                    elif gov["stage"] > 0:
                        gov["cool_since"] = None

                    if desired_stage != gov["stage"]:
                        gov["stage"] = desired_stage
                        if desired_stage == 3:
                            tw, th, tfps = min(bw, 1280), min(bh, 720), min(bfps, 24)
                            LOG.warning("Gobernador termico NIVEL 3 (%.1f C >= %.1f C): bajando a %sx%s@%s", temp_c, CRIT_C, tw, th, tfps)
                            state.update_config(_persist=False, width=tw, height=th, fps=tfps)
                        elif desired_stage == 2:
                            tw, th, tfps = min(bw, 1280), min(bh, 720), min(bfps, 30)
                            LOG.warning("Gobernador termico NIVEL 2 (%.1f C >= %.1f C): bajando a %sx%s@%s", temp_c, HOT_C, tw, th, tfps)
                            state.update_config(_persist=False, width=tw, height=th, fps=tfps)
                        elif desired_stage == 1:
                            tw = min(bw, 1920)
                            th = min(bh, 1080) if bw > 1920 else bh
                            tfps = min(bfps, 30)
                            if (tw, th, tfps) != (state.target_width, state.target_height, state.target_fps):
                                LOG.warning("Gobernador termico NIVEL 1 (%.1f C >= %.1f C): ajustando a %sx%s@%s", temp_c, WARM_C, tw, th, tfps)
                                state.update_config(_persist=False, width=tw, height=th, fps=tfps)
                        else:
                            LOG.info("Gobernador termico: %.1f C estable, restaurando perfil base %sx%s@%s", temp_c, bw, bh, bfps)
                            state.update_config(_persist=False, width=bw, height=bh, fps=bfps)
            except Exception as exc:
                LOG.debug("Telemetry error: %s", exc)
                state.set_telemetry(None, False, False, None, "desconectado")
            finally:
                if ld is not None:
                    try:
                        await ld.close()
                    except Exception:
                        pass

            slept = 0.0
            while slept < interval_s and not stop_event.is_set():
                await asyncio.sleep(0.5)
                slept += 0.5

    try:
        asyncio.run(_poll_loop())
    except Exception:
        pass

def run_self_test(width: int, height: int, fps: int) -> int:
    crt, key, ca = ensure_tls_certificates(CERT_DIR, ["127.0.0.1"])
    qr = render_qr_bgr("https://127.0.0.1:8443/", 160)
    sink = UnifiedVirtualCamSink(width=width, height=height, fps=fps)
    try:
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:, :] = (40, 210, 90)
        sink.push_bgr(frame)
        time.sleep(0.12)
        print(
            f"[self-test] OK certs={crt.name},{key.name},{ca.name} "
            f"qr={qr.shape[0]}x{qr.shape[1]} shm={OBS_SHM_NAME} size={sink.total_size} ({width}x{height}@{fps}fps)"
        )
        return 0
    finally:
        sink.close()

async def serve_servers(
    https_app: Optional[FastAPI],
    preview_app: FastAPI,
    https_port: int,
    preview_port: int,
    crt: Optional[Path],
    key: Optional[Path],
    stop_event: threading.Event,
) -> None:
    servers: list[uvicorn.Server] = []
    preview_cfg = uvicorn.Config(
        preview_app, host="127.0.0.1", port=preview_port, log_level="warning", log_config=None, ws="wsproto"
    )
    servers.append(uvicorn.Server(preview_cfg))
    if https_app is not None and crt is not None and key is not None:
        https_cfg = uvicorn.Config(
            https_app,
            host="0.0.0.0",
            port=https_port,
            ssl_certfile=str(crt),
            ssl_keyfile=str(key),
            log_level="warning",
            log_config=None,
            ws="wsproto",
        )
        servers.append(uvicorn.Server(https_cfg))

    async def monitor_stop() -> None:
        while not stop_event.is_set():
            await asyncio.sleep(0.25)
        for srv in servers:
            srv.should_exit = True

    tasks = [asyncio.create_task(srv.serve()) for srv in servers]
    watcher = asyncio.create_task(monitor_stop())
    try:
        await asyncio.gather(*tasks)
    finally:
        watcher.cancel()

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Senior iPhone Direct Camera Engine para OBS Studio.")
    parser.add_argument(
        "--mode",
        choices=("auto", "usb-direct", "safari"),
        default="auto",
        help="auto = hotplug USB directo + fallback Safari QR; usb-direct = solo USB; safari = solo Safari",
    )
    parser.add_argument("--width", type=int, default=None, help="Ancho OBS opcional (sobreescribe config.json)")
    parser.add_argument("--height", type=int, default=None, help="Alto OBS opcional (sobreescribe config.json)")
    parser.add_argument("--fps", type=int, default=None, help="FPS objetivo opcional (sobreescribe config.json)")
    parser.add_argument("--https-port", type=int, default=8443, help="Puerto HTTPS Safari")
    parser.add_argument("--preview-port", type=int, default=8788, help="Puerto HTTP local OBS")
    parser.add_argument("--udid", type=str, default=None, help="UDID explicito opcional")
    parser.add_argument("--codec", choices=("h264", "hevc"), default=None, help="Codec USB opcional")
    parser.add_argument("--no-gui", action="store_true", help="Sin ventana grafica (solo OBS/HTTP)")
    parser.add_argument("--self-test", action="store_true", help="Valida TLS, QR y shm OBSVirtualCamVideo")
    parser.add_argument("--teardown", action="store_true", help="Ejecuta solo el desmontaje de iPhone (kill app y lock) y sale")
    parser.add_argument("--no-elevate", action="store_true", help="Ejecuta sin solicitar UAC")
    parser.add_argument("--elevate", action="store_true", help="Fuerza elevacion UAC")
    return parser.parse_args()

def teardown_ios_device(
    serial: Optional[str] = None, timeout_s: float = 3.0, lock_screen: bool = True
) -> None:
    async def _async_teardown():
        ld = None
        try:
            ld = await create_using_usbmux(serial=serial)

            try:
                async with asyncio.timeout(1.2):
                    async with DvtProvider(ld) as dvt:
                        async with ProcessControl(dvt) as pc:
                            for bundle_id in USB_CAM_BUNDLE_CANDIDATES:
                                pid = await pc.process_identifier_for_bundle_identifier(bundle_id)
                                if pid:
                                    LOG.info("Terminando proceso %s (PID %s) en iPhone...", bundle_id, pid)
                                    await pc.kill(pid)
            except Exception as kill_err:
                LOG.debug("DVT kill aviso: %s", kill_err)

            if lock_screen:
                try:
                    async with NotificationProxyService(ld) as np:
                        LOG.info("Solicitando bloqueo de pantalla de iPhone (com.apple.springboard.lock)...")
                        await np.notify_post("com.apple.springboard.lock")
                except Exception as np_err:
                    LOG.debug("NotificationProxy lock aviso: %s", np_err)

            LOG.info("Camara cerrada: el iPhone apaga la pantalla por Bloqueo automatico (30 s configurado).")
        except Exception as exc:
            LOG.debug("Teardown iOS aviso de conexion: %s", exc)
        finally:
            if ld is not None:
                try:
                    await ld.close()
                except Exception:
                    pass

    try:
        asyncio.run(asyncio.wait_for(_async_teardown(), timeout=timeout_s))
        LOG.info("iPhone liberado limpiamente.")
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            TEARDOWN_DONE_FILE.write_text("1", encoding="utf-8")
        except Exception:
            pass
    except Exception as exc:
        LOG.debug("Teardown iOS finalizo con: %s", exc)

def _run_engine() -> int:
    TEARDOWN_DONE_FILE.unlink(missing_ok=True)
    args = parse_args()
    cfg = load_config(CONFIG_PATH)
    if args.width is not None:
        cfg["width"] = args.width
    if args.height is not None:
        cfg["height"] = args.height
    if args.fps is not None:
        cfg["fps"] = args.fps
    if args.codec is not None:
        cfg["codec"] = args.codec
    save_config(cfg, CONFIG_PATH)

    if args.teardown:
        lock_on_exit = bool(cfg.get("ios_lock_on_exit", True))
        teardown_ios_device(serial=args.udid, timeout_s=3.0, lock_screen=lock_on_exit)
        return 0

    if args.self_test:
        return run_self_test(int(cfg["width"]), int(cfg["height"]), int(cfg["fps"]))

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    WORKER_PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    _engine_mutex = None
    if sys.platform == "win32":
        try:
            import ctypes
            _engine_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\iPhoneCamEngineSingleton")
            if ctypes.windll.kernel32.GetLastError() == 183:
                LOG.warning("Otra instancia del motor de camara ya esta ejecutandose (pid=%s). Saliendo.", os.getpid())
                return 0
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00000080)
        except Exception:
            pass

    LOG.info(
        "Iniciando iPhone Direct Camera pid=%s mode=%s %sx%s@%s codec=%s",
        os.getpid(),
        args.mode,
        cfg["width"],
        cfg["height"],
        cfg["fps"],
        cfg["codec"],
    )
    sink = UnifiedVirtualCamSink(width=int(cfg["width"]), height=int(cfg["height"]), fps=int(cfg["fps"]))
    lan_ips = get_lan_ipv4_addresses() or ["127.0.0.1"]
    https_urls = [f"https://{ip}:{args.https_port}/" for ip in lan_ips]
    crt, key, ca = ensure_tls_certificates(CERT_DIR, lan_ips)

    state = FrameRelayState(
        sink=sink,
        initial_cfg=cfg,
        qr_url=https_urls[0] if args.mode in ("auto", "safari") else None,
    )
    stop_event = threading.Event()

    def _on_signal(_sig: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _on_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _on_signal)

    https_app = (
        build_https_app(state, ca, int(cfg["width"]), int(cfg["height"]), int(cfg["fps"]))
        if args.mode in ("auto", "safari")
        else None
    )
    preview_app = build_local_preview_app(state, https_urls, args.preview_port)

    usb_thread: Optional[threading.Thread] = None
    telemetry_thread: Optional[threading.Thread] = None
    if args.mode in ("auto", "usb-direct"):
        usb_thread = threading.Thread(
            target=run_usb_hotplug_thread,
            args=(args.udid, state, stop_event),
            name="usb-hotplug-rx",
            daemon=True,
        )
        usb_thread.start()
        telemetry_thread = threading.Thread(
            target=run_telemetry_worker,
            args=(args.udid, state, stop_event, 10.0),
            name="usb-telemetry-poller",
            daemon=True,
        )
        telemetry_thread.start()
    else:
        state.set_status(f"Modo Safari QR activo: abre {https_urls[0]}")

    server_thread = threading.Thread(
        target=lambda: asyncio.run(
            serve_servers(
                https_app=https_app,
                preview_app=preview_app,
                https_port=args.https_port,
                preview_port=args.preview_port,
                crt=crt if https_app is not None else None,
                key=key if https_app is not None else None,
                stop_event=stop_event,
            )
        ),
        name="webcam-http-servers",
        daemon=True,
    )
    server_thread.start()

    try:
        if args.no_gui:
            while not stop_event.is_set():
                stop_event.wait(0.3)
        else:
            run_studio_gui(state, https_urls if https_app is not None else [], args.preview_port, stop_event)
    finally:
        stop_event.set()
        try:
            if usb_thread is not None:
                usb_thread.join(timeout=2.0)
        except Exception:
            pass
        try:
            if telemetry_thread is not None:
                telemetry_thread.join(timeout=1.0)
        except Exception:
            pass
        try:
            server_thread.join(timeout=2.0)
        except Exception:
            pass
        try:
            if hasattr(state, "faceswap") and state.faceswap is not None:
                state.faceswap.release()
        except Exception:
            pass
        try:
            if hasattr(state, "recorder") and state.recorder.is_recording:
                state.stop_cinema_recording()
        except Exception:
            pass
        try:
            state.flush_config()
        except Exception:
            pass
        try:
            sink.close()
        except Exception:
            pass
        try:
            WORKER_PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass

        try:
            active_serial = getattr(state, "active_serial", None) or args.udid
            lock_on_exit = bool(cfg.get("ios_lock_on_exit", True))
            teardown_ios_device(serial=active_serial, timeout_s=3.0, lock_screen=lock_on_exit)
        except Exception as td_err:
            LOG.debug("Aviso teardown dispositivo: %s", td_err)

        LOG.info("Sesion finalizada limpiamente")
    return 0

def main() -> int:
    code = 0
    try:
        code = _run_engine()
    except KeyboardInterrupt:
        code = 0
    except Exception as exc:
        LOG.exception("Error general no capturado en el motor: %s", exc)
        code = 0
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)

if __name__ == "__main__":
    raise SystemExit(main())
