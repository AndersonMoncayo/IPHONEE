import asyncio
import io
import time
import subprocess
import sys
from pathlib import Path
from pymobiledevice3 import usbmux
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.screenshot import ScreenshotService
from PIL import Image

async def test_old_version():
    print("--- PASO 1: VERIFICACION INICIAL ---")
    subprocess.run(["taskkill", "/F", "/IM", "iPhoneCam.exe"], capture_output=True)

    # 1. Comprobar puerto 4699
    mux = await usbmux.create_mux()
    devs = await usbmux.list_devices()
    usb_devs = [d for d in devs if d.is_usb] or devs
    target = usb_devs[0]
    p4699 = False
    try:
        s = await mux.connect(target, 4699)
        s.close()
        p4699 = True
    except Exception:
        p4699 = False
    await mux.close()
    print(f"Estado inicial puerto 4699 (app corriendo): {p4699}")

    # 2. Comprobar estado de pantalla
    ld = await create_using_usbmux()
    shot_before = await ScreenshotService(ld).take_screenshot()
    img_b = Image.open(io.BytesIO(shot_before))
    ext_b = img_b.getextrema()
    is_awake_b = ext_b != ((0, 0), (0, 0), (0, 0))
    print(f"Pantalla ANTES: {'ENCENDIDA' if is_awake_b else 'CAPTURA NEGRA'} | Extrema: {ext_b}")
    
    out_dir = Path(r"C:\Users\MONCAYO\Desktop\iPhoness\captures")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "screen_before_old_test.png").write_bytes(shot_before)

    # 3. Lanzar version vieja
    old_exe = r"C:\Users\MONCAYO\Desktop\iPhoneSIRVE\iPhone\iPhoneCam.exe"
    old_dir = r"C:\Users\MONCAYO\Desktop\iPhoneSIRVE\iPhone"
    print(f"Lanzando ejecutable viejo: {old_exe}")
    p = subprocess.Popen([old_exe], cwd=old_dir)
    print(f"Proceso viejo iniciado con PID: {p.pid}")

    # 4. Monitorear durante 15 segundos cada 1s
    screen_woke = False
    ext_woke = None
    t0 = time.perf_counter()
    for i in range(15):
        await asyncio.sleep(1.0)
        try:
            ld_chk = await create_using_usbmux()
            shot = await ScreenshotService(ld_chk).take_screenshot()
            img = Image.open(io.BytesIO(shot))
            ext = img.getextrema()
            is_on = ext != ((0, 0), (0, 0), (0, 0))
            elapsed = time.perf_counter() - t0
            print(f"  T+{elapsed:.1f}s: Pantalla {'ENCENDIDA' if is_on else 'CAPTURA NEGRA'} | Extrema: {ext}")
            if is_on and not screen_woke:
                screen_woke = True
                ext_woke = ext
                (out_dir / "screen_after_old_test.png").write_bytes(shot)
                print("  ALERTA: LA PANTALLA SE HA ENCENDIDO!")
                break
        except Exception as e:
            print(f"  T+{time.perf_counter() - t0:.1f}s: Error en captura: {e}")

    # 5. Terminar proceso viejo
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    subprocess.run(["taskkill", "/F", "/IM", "iPhoneCam.exe"], capture_output=True)

    print("\n=== RESULTADO FINAL REPRODUCCION CON VERSION VIEJA ===")
    print(f"Se encendio la pantalla?: {screen_woke}")
    if ext_woke:
        print(f"Extrema detectada: {ext_woke}")

    # Leer session.log de la version vieja
    old_log = Path(r"C:\Users\MONCAYO\Desktop\iPhoneSIRVE\iPhone\logs\session.log")
    if old_log.exists():
        print("\n--- ULTIMAS LINEAS DE LOG VERSION VIEJA ---")
        lines = old_log.read_text(encoding="utf-8", errors="ignore").splitlines()
        for l in lines[-20:]:
            print(" ", l)

if __name__ == "__main__":
    asyncio.run(test_old_version())
