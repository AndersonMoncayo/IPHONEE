import ctypes
import struct
import time
import asyncio
import io
from ctypes import wintypes
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.screenshot import ScreenshotService
from PIL import Image

kernel32 = ctypes.windll.kernel32
IOCTL_USB_HUB_CYCLE_PORT = 0x220414
hub_path = r"\\.\USB#ROOT_HUB30#5&4087d53&0&0#{f18a0e88-c30c-11d0-8815-00a0c906bed8}"

async def test_cycle():
    # 1. Estado antes
    ld = await create_using_usbmux()
    shot_b = await ScreenshotService(ld).take_screenshot()
    ext_b = Image.open(io.BytesIO(shot_b)).getextrema()
    is_on_b = ext_b != ((0, 0), (0, 0), (0, 0))
    print(f"Pantalla ANTES de cycle: {'ENCENDIDA' if is_on_b else 'CAPTURA NEGRA'} | Extrema: {ext_b}")

    # 2. Abrir hub y ciclar puerto 5 con 12 bytes
    h = kernel32.CreateFileW(hub_path, 0xC0000000, 3, None, 3, 0, None)
    if h == -1:
        print("Error abriendo hub:", kernel32.GetLastError())
        return

    in_buf = bytearray(12)
    struct.pack_into("<I", in_buf, 0, 5) # Port 5
    out_buf = ctypes.create_string_buffer(12)
    ret = wintypes.DWORD()
    print("Enviando IOCTL_USB_HUB_CYCLE_PORT (12 bytes) a puerto 5...")
    ok = kernel32.DeviceIoControl(h, IOCTL_USB_HUB_CYCLE_PORT, bytes(in_buf), 12, out_buf, 12, ctypes.byref(ret), None)
    err = kernel32.GetLastError()
    kernel32.CloseHandle(h)
    print(f"DeviceIoControl ok: {bool(ok)} | Bytes ret: {ret.value} | GetLastError: {err}")

    # 3. Monitorear pantalla
    print("Monitoreando estado de pantalla tras el ciclo USB...")
    for step in range(1, 12):
        await asyncio.sleep(0.8)
        try:
            ld_after = await create_using_usbmux()
            shot = await ScreenshotService(ld_after).take_screenshot()
            ext = Image.open(io.BytesIO(shot)).getextrema()
            is_on = ext != ((0, 0), (0, 0), (0, 0))
            print(f"  Paso {step} (T+{step*0.8:.1f}s): Pantalla {'ENCENDIDA' if is_on else 'CAPTURA NEGRA'} | Extrema: {ext}")
            if is_on:
                print("\n***************************************************************")
                print("*** DESCUBRIMIENTO CONFIRMADO: PANTALLA ENCENDIDA POR USB! ***")
                print("***************************************************************")
                return True
        except Exception as e:
            print(f"  Paso {step} (T+{step*0.8:.1f}s): Bus USB re-enumerando ({type(e).__name__})...")

    print("\nLa pantalla continuo en captura negra tras el ciclo USB.")
    return False

if __name__ == "__main__":
    asyncio.run(test_cycle())
