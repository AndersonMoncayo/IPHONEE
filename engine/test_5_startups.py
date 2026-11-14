import asyncio
import io
import os
import statistics
import struct
import subprocess
import time
from pathlib import Path
import ctypes
from PIL import Image
from pymobiledevice3 import usbmux
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.screenshot import ScreenshotService
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.process_control import ProcessControl
from pymobiledevice3.services.mobile_image_mounter import auto_mount

BUNDLE_ID = "iriun.usb.webcam"
EXE_PATH = r"C:\Users\MONCAYO\Desktop\iPhoness\iPhoneCam.exe"
ROOT_DIR = Path(r"C:\Users\MONCAYO\Desktop\iPhoness")
LATENCY_FILE = ROOT_DIR / "logs" / "last_startup_latency.txt"
user32 = ctypes.windll.user32
WM_CLOSE = 0x0010

async def is_screen_awake(serial: str) -> bool:
    try:
        ld = await create_using_usbmux(serial=serial)
        shot = await ScreenshotService(ld).take_screenshot()
        ext = Image.open(io.BytesIO(shot)).getextrema()
        return ext != ((0, 0), (0, 0), (0, 0))
    except Exception:
        return False

async def ensure_app_closed(target):
    try:
        ld = await create_using_usbmux(serial=target.serial)
        async with asyncio.timeout(3.5):
            async with DvtProvider(ld) as dvt:
                async with ProcessControl(dvt) as pc:
                    pid = await pc.process_identifier_for_bundle_identifier(BUNDLE_ID)
                    if pid:
                        print(f"    Cerrando proceso previo {BUNDLE_ID} (PID {pid})...")
                        await pc.kill(pid)
    except Exception:
        pass

    for _ in range(12):
        await asyncio.sleep(0.2)
        mux = await usbmux.create_mux()
        try:
            s = await mux.connect(target, 4699)
            s.close()
            await mux.close()
        except Exception:
            await mux.close()
            return
    print("    Aviso: puerto 4699 continuo respondiendo")

def close_launcher():
    titles = [
        "iPhone Studio Camera • by Moncayo",
        "iPhone Studio Camera",
        "iPhone Direct Camera (OBS 2K)",
        "iPhone Direct Camera (1920x1080)",
        "iPhone Direct Camera (2560x1440)",
    ]
    hwnd = None
    for _ in range(30):
        for t in titles:
            h = user32.FindWindowW(None, t)
            if h:
                hwnd = h
                break
        if hwnd:
            break
        time.sleep(0.1)
    if hwnd:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    time.sleep(1.8)
    # Limpiar cualquier proceso remanente
    subprocess.run(["taskkill", "/F", "/IM", "iPhoneCam.exe"], capture_output=True)

async def run_benchmark():
    print("==================================================================")
    print("BENCHMARK DE 5 ARRANQUES SEGUIDOS (.EXE CERRADO Y APP CERRADA)")
    print("==================================================================")
    subprocess.run(["taskkill", "/F", "/IM", "iPhoneCam.exe"], capture_output=True)

    devices = await usbmux.list_devices()
    usb_devs = [d for d in devices if d.is_usb] or devices
    if not usb_devs:
        print("ERROR: No hay ningun iPhone conectado por USB.")
        return
    target = usb_devs[0]

    awake = await is_screen_awake(target.serial)
    if not awake:
        print("\n[ATENCION]: La pantalla del iPhone esta actualmente en CAPTURA NEGRA.")
        print("Por favor presiona el boton Inicio / enciende la pantalla para desbloquear al Inicio.")
        print("Esperando a que la pantalla se encienda (max 60s)...")
        t_w = time.perf_counter()
        while time.perf_counter() - t_w < 60.0:
            await asyncio.sleep(0.5)
            awake = await is_screen_awake(target.serial)
            if awake:
                print("Pantalla encendida detectada!")
                break
        if not awake:
            print("Tiempo de espera agotado. Por favor enciende el iPhone y reintenta.")
            return

    # Asegurar DDI
    try:
        ld = await create_using_usbmux(serial=target.serial)
        await auto_mount(ld)
    except Exception:
        pass

    results_exe = []
    results_py = []

    for trial in range(1, 6):
        print(f"\n--- Corrida {trial}/5 ---")
        # 1. Asegurar app cerrada en iPhone
        print("  1. Asegurando app iriun.usb.webcam cerrada en iPhone...")
        await ensure_app_closed(target)

        # 2. Asegurar exe cerrado y limpiar archivo de latencia
        LATENCY_FILE.unlink(missing_ok=True)
        subprocess.run(["taskkill", "/F", "/IM", "iPhoneCam.exe"], capture_output=True)
        await asyncio.sleep(0.5)

        # 3. Lanzar iPhoneCam.exe
        print(f"  2. Lanzando {EXE_PATH}...")
        t_launch = time.perf_counter()
        proc = subprocess.Popen([EXE_PATH, "--no-elevate"], cwd=str(ROOT_DIR))

        # 4. Esperar primer frame decodificado
        t_first_frame = None
        lat_exe = None
        lat_py = None
        for _ in range(75): # max 15s
            await asyncio.sleep(0.2)
            if LATENCY_FILE.exists():
                try:
                    txt = LATENCY_FILE.read_text(encoding="utf-8").strip()
                    parts = dict(p.split("=") for p in txt.split())
                    lat_exe = float(parts.get("exe", 0.0))
                    lat_py = float(parts.get("python", 0.0))
                    t_first_frame = time.perf_counter() - t_launch
                    break
                except Exception:
                    pass

        if t_first_frame is not None:
            results_exe.append(lat_exe if lat_exe else t_first_frame)
            results_py.append(lat_py)
            print(f"  RESULTADO Corrida {trial}: Primer frame decodificado en {lat_exe:.4f} s (desde exe) / {lat_py:.4f} s (desde python)")
        else:
            print(f"  FALLO Corrida {trial}: Timeout esperando primer frame tras 15s")

        # 5. Cerrar launcher
        close_launcher()
        await asyncio.sleep(1.0)

    print("\n==================================================================")
    print("RESUMEN DE LAS 5 CORRIDAS (TIEMPO A PRIMER FRAME EN OBS)")
    print("==================================================================")
    if results_exe:
        med = statistics.median(results_exe)
        mn = min(results_exe)
        mx = max(results_exe)
        rng = mx - mn
        for i, val in enumerate(results_exe, 1):
            print(f"  Corrida {i}: {val:.4f} s")
        print(f"\n  Mediana: {med:.4f} s")
        print(f"  Minimo:  {mn:.4f} s")
        print(f"  Maximo:  {mx:.4f} s")
        print(f"  Rango:   {rng:.4f} s")
    else:
        print("No se registraron mediciones exitosas.")

if __name__ == "__main__":
    asyncio.run(run_benchmark())
