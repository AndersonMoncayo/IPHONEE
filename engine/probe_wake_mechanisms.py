import asyncio
import io
import time
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.screenshot import ScreenshotService
from pymobiledevice3.services.notification_proxy import NotificationProxyService
from pymobiledevice3.services.installation_proxy import InstallationProxyService
from pymobiledevice3.services.afc import AfcService
from pymobiledevice3.services.diagnostics import DiagnosticsService
from PIL import Image

async def probe():
    print("=== INICIANDO PRUEBA DE CANDIDATOS DE ENCENDIDO ===")

    async def check(name):
        await asyncio.sleep(0.4)
        try:
            ld_s = await create_using_usbmux()
            shot = await ScreenshotService(ld_s).take_screenshot()
            ext = Image.open(io.BytesIO(shot)).getextrema()
            is_on = ext != ((0, 0), (0, 0), (0, 0))
            print(f"  [{name}] -> Pantalla: {'ENCENDIDA' if is_on else 'CAPTURA NEGRA'} | Extrema: {ext}")
            return is_on
        except Exception as e:
            print(f"  [{name}] -> Error capturando: {e}")
            return False

    # Estado inicial
    await check("Estado Inicial")

    # Candidato c: Notificaciones de NotificationProxy
    notifs = [
        "com.apple.itunes-client.syncDidStart",
        "com.apple.springboard.displayStatus",
        "com.apple.springboard.hasBlankedScreen",
        "com.apple.springboard.cameraNotification",
        "com.apple.mobile.lockdown.heartbeat",
        "com.apple.springboard.powerAssertionExpired",
        "com.apple.itunes-client.syncDidFinish",
    ]
    for n in notifs:
        try:
            ld_n = await create_using_usbmux()
            async with NotificationProxyService(ld_n) as np:
                await np.notify_post(n)
            if await check(f"Notif: {n}"):
                print(f"*** EXITO: Notificacion {n} ENCENDIO LA PANTALLA ***")
                return
        except Exception as e:
            print(f"  Error en {n}: {e}")

    # Candidato b: InstallationProxy lookup
    try:
        ld_i = await create_using_usbmux()
        async with InstallationProxyService(ld_i) as ip:
            await ip.get_apps()
        if await check("InstallationProxy lookup"):
            print("*** EXITO: InstallationProxy ENCENDIO LA PANTALLA ***")
            return
    except Exception as e:
        print(f"  Error en InstallationProxy: {e}")

    # Candidato d: AFC listdir
    try:
        ld_a = await create_using_usbmux()
        async with AfcService(ld_a) as afc:
            await afc.listdir("/")
        if await check("AFC listdir"):
            print("*** EXITO: AFC ENCENDIO LA PANTALLA ***")
            return
    except Exception as e:
        print(f"  Error en AFC: {e}")

    # Candidato d: Diagnostics get_battery
    try:
        ld_d = await create_using_usbmux()
        async with DiagnosticsService(ld_d) as diag:
            await diag.get_battery()
        if await check("Diagnostics get_battery"):
            print("*** EXITO: Diagnostics ENCENDIO LA PANTALLA ***")
            return
    except Exception as e:
        print(f"  Error en Diagnostics: {e}")

    print("\nNinguna notificacion ni servicio estandar de lockdown encendio la pantalla.")

if __name__ == "__main__":
    asyncio.run(probe())
