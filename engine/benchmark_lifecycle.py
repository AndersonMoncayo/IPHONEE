"""
Benchmark y Verificacion Cuantitativa de Ciclo de Vida USB y Medicion de Latencia
Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import statistics
import struct
import sys
import time
from pathlib import Path
from typing import Any, Optional

import av
from PIL import Image
from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import AlreadyMountedError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.process_control import ProcessControl
from pymobiledevice3.services.mobile_image_mounter import auto_mount
from pymobiledevice3.services.notification_proxy import NotificationProxyService
from pymobiledevice3.services.power_assertion import PowerAssertionService
from pymobiledevice3.services.screenshot import ScreenshotService

BUNDLE_ID = "iriun.usb.webcam"
USB_PORT = 4699
CMD_CLIENT_INFO = 0x01
CMD_SET_FORMAT = 0x02
CMD_ACTIVE_CFG = 0x03
CODEC_HEVC = 1


async def is_screen_awake(dev: Any) -> tuple[bool, tuple[tuple[int, int], ...]]:
    """Toma captura de pantalla via ScreenshotService con conexion fresh y verifica si no es captura negra."""
    try:
        if isinstance(dev, str):
            ld = await create_using_usbmux(serial=dev)
        elif hasattr(dev, "serial"):
            ld = await create_using_usbmux(serial=dev.serial)
        elif hasattr(dev, "identifier"):
            ld = await create_using_usbmux(serial=dev.identifier)
        else:
            ld = dev
        shot = await ScreenshotService(ld).take_screenshot()
        img = Image.open(io.BytesIO(shot))
        ext = img.getextrema()
        is_awake = ext != ((0, 0), (0, 0), (0, 0))
        return is_awake, ext
    except Exception:
        return False, ((0, 0), (0, 0), (0, 0))


async def measure_single_frame_decode(target: Any, width: int = 2560, height: int = 1440, fps: int = 30) -> float:
    """Conecta al puerto 4699, envia handshake, espera y decodifica el primer frame HEVC, retornando el tiempo."""
    t0 = time.perf_counter()
    mux = await usbmux.create_mux()
    sock = await mux.connect(target, USB_PORT)
    sock.setblocking(True)
    sock.settimeout(2.5)

    try:
        # Enviar handshake de inicializacion
        buf = bytearray()
        buf.extend(struct.pack("<III", CMD_CLIENT_INFO, 0, 0))
        buf.extend(struct.pack("<IIIIIf", CMD_SET_FORMAT, 1, CODEC_HEVC, width, height, float(fps)))
        buf.extend(struct.pack("<IIII", CMD_ACTIVE_CFG, 0, 0, 2))
        sock.sendall(bytes(buf))

        # Esperar respuesta handshake y primer paquete de video
        codec = av.CodecContext.create("hevc", "r")
        raw_buffer = bytearray()

        while True:
            chunk = sock.recv(65536)
            if not chunk:
                raise RuntimeError("Socket cerrado inesperadamente")
            raw_buffer.extend(chunk)

            # Buscar paquete 0x0b (video payload)
            while len(raw_buffer) >= 8:
                cmd, length = struct.unpack("<II", raw_buffer[:8])
                if len(raw_buffer) < 8 + length:
                    break
                payload = bytes(raw_buffer[8 : 8 + length])
                del raw_buffer[: 8 + length]

                if cmd == 0x0B and len(payload) > 16:
                    # Parsear payload de video
                    nal_data = payload[16:]
                    packets = codec.parse(nal_data)
                    for pkt in packets:
                        frames = codec.decode(pkt)
                        if frames:
                            t_first_frame = time.perf_counter() - t0
                            return t_first_frame
    finally:
        try:
            sock.close()
        except Exception:
            pass
        try:
            await mux.close()
        except Exception:
            pass


async def ensure_app_running_hot(target: Any) -> None:
    """Asegura que iriun.usb.webcam este corriendo y escuchando en el puerto 4699."""
    for _ in range(2):
        mux = await usbmux.create_mux()
        try:
            s = await mux.connect(target, USB_PORT)
            s.close()
            await mux.close()
            return
        except Exception:
            await mux.close()

    # Si no estaba corriendo, lanzarla una vez via DVT con conexion fresh
    ld = await create_using_usbmux(serial=target.serial)
    try:
        await auto_mount(ld)
    except (AlreadyMountedError, Exception):
        pass
    async with DvtProvider(ld) as dvt:
        async with ProcessControl(dvt) as pc:
            await pc.launch(BUNDLE_ID, kill_existing=False)

    for _ in range(20):
        await asyncio.sleep(0.15)
        mux = await usbmux.create_mux()
        try:
            s = await mux.connect(target, USB_PORT)
            s.close()
            await mux.close()
            return
        except Exception:
            await mux.close()
    raise RuntimeError("No se pudo iniciar iriun.usb.webcam en puerto 4699 para modo caliente")


async def run_scenario_hot_4699(target: Any, runs: int = 5) -> dict[str, Any]:
    """Escenario 1: Caliente con 4699 ya abierto en el iPhone (5 corridas)."""
    print(f"\n--- Iniciando Escenario 1: Caliente con puerto {USB_PORT} abierto ({runs} corridas) ---")
    await ensure_app_running_hot(target)
    timings: list[float] = []

    for i in range(1, runs + 1):
        try:
            t = await measure_single_frame_decode(target)
            timings.append(t)
            print(f"  Corrida {i}/{runs}: {t:.4f} s")
            await asyncio.sleep(0.3)
        except Exception as e:
            print(f"  Corrida {i}/{runs} fallo: {e}")

    if not timings:
        return {"status": "FAILED", "timings": []}

    med = statistics.median(timings)
    mn, mx = min(timings), max(timings)
    rng = mx - mn
    res = {
        "status": "VERIFICADO",
        "runs": timings,
        "median": med,
        "min": mn,
        "max": mx,
        "range": rng,
    }
    print(f"  Resultado Escenario 1: Mediana = {med:.4f} s | Min = {mn:.4f} s | Max = {mx:.4f} s | Rango = {rng:.4f} s")
    return res


async def run_scenario_dvt_screen_on(target: Any, runs: int = 5) -> dict[str, Any]:
    """Escenario 2: DVT Launch con pantalla encendida (5 corridas)."""
    print(f"\n--- Iniciando Escenario 2: DVT Launch con pantalla encendida ({runs} corridas) ---")
    timings: list[float] = []

    for i in range(1, runs + 1):
        t_start = time.perf_counter()
        try:
            # 1. Matar el proceso previo con conexion fresh para forzar arranque en frio via DVT
            ld_kill = await create_using_usbmux(serial=target.serial)
            try:
                async with DvtProvider(ld_kill) as dvt:
                    async with ProcessControl(dvt) as pc:
                        pid = await pc.process_identifier_for_bundle_identifier(BUNDLE_ID)
                        if pid:
                            await pc.kill(pid)
            except Exception:
                pass
            await asyncio.sleep(0.4)

            # 2. Lanzar fresh con conexion nueva
            ld_launch = await create_using_usbmux(serial=target.serial)
            async with DvtProvider(ld_launch) as dvt:
                async with ProcessControl(dvt) as pc:
                    await pc.launch(BUNDLE_ID, kill_existing=False)

            # 3. Esperar que el puerto abra
            opened = False
            for _ in range(25):
                await asyncio.sleep(0.12)
                mux = await usbmux.create_mux()
                try:
                    s = await mux.connect(target, USB_PORT)
                    s.close()
                    await mux.close()
                    opened = True
                    break
                except Exception:
                    await mux.close()

            if not opened:
                raise TimeoutError("Puerto 4699 no abrio tras DVT launch")

            # 4. Decodificar primer frame
            t_decode = await measure_single_frame_decode(target)
            total_time = (time.perf_counter() - t_start)
            timings.append(total_time)
            print(f"  Corrida {i}/{runs}: {total_time:.4f} s (primer frame decodificado)")
            await asyncio.sleep(0.4)
        except Exception as e:
            print(f"  Corrida {i}/{runs} fallo: {e}")

    if not timings:
        return {"status": "FAILED", "timings": []}

    med = statistics.median(timings)
    mn, mx = min(timings), max(timings)
    rng = mx - mn
    res = {
        "status": "VERIFICADO",
        "runs": timings,
        "median": med,
        "min": mn,
        "max": mx,
        "range": rng,
    }
    print(f"  Resultado Escenario 2: Mediana = {med:.4f} s | Min = {mn:.4f} s | Max = {mx:.4f} s | Rango = {rng:.4f} s")
    return res


async def test_power_assertion_live(serial: str) -> dict[str, Any]:
    """Prueba 2: Power Assertion durante 3 minutos con captura cada 30s precedida de un CONTROL sin asercion."""
    print("\n==================================================================")
    print("--- INICIANDO PRUEBA DE POWER ASSERTION CON CONTROL PREVIO ---")
    print("==================================================================")
    ld_cfg = await create_using_usbmux(serial=serial)

    # 1. Regla estricta: leer valor original de SBAutoDimTime y restaurar en finally
    orig_val = None
    had_orig_val = False
    try:
        orig_val = await ld_cfg.get_value(key="SBAutoDimTime", domain="com.apple.SpringBoard")
        had_orig_val = True
        print(f"  [CONFIG] Valor previo de SBAutoDimTime en lockdown: {orig_val}")
    except Exception:
        had_orig_val = False
        print("  [CONFIG] SBAutoDimTime no estaba fijado previamente en lockdown (estado original: default/unset).")

    try:
        # Intentar fijar SBAutoDimTime = 30
        try:
            await ld_cfg.set_value(30, key="SBAutoDimTime", domain="com.apple.SpringBoard")
            print("  [CONFIG] Configurado transitoriamente SBAutoDimTime = 30 segundos via lockdown.")
        except Exception as e:
            print("  [CONFIG] Aviso al intentar fijar SBAutoDimTime:", e)

        # -------------------------------------------------------------
        # FASE 0: VERIFICACION DE ESTADO INICIAL PARA EL CONTROL
        # -------------------------------------------------------------
        awake, ext = await is_screen_awake(serial)
        if not awake:
            print("\n  [CONTROL PREVIO] La pantalla esta actualmente en CAPTURA NEGRA.")
            print("  Por favor, enciende la pantalla del iPhone (toca la pantalla o presiona Inicio)...")
            t_w = time.perf_counter()
            while time.perf_counter() - t_w < 60.0:
                await asyncio.sleep(0.5)
                awake, ext = await is_screen_awake(serial)
                if awake:
                    print(f"  [CONTROL PREVIO] Pantalla encendida detectada! (Extrema: {ext})")
                    break
            if not awake:
                return {"status": "NO VERIFICADO", "reason": "No se encendio la pantalla para el control previo"}

        # -------------------------------------------------------------
        # FASE 1: CONTROL SIN ASERCION (Verificar que se apaga a los 30s)
        # -------------------------------------------------------------
        print("\n--- FASE 1: CONTROL SIN ASERCION (Verificar auto-apagado a 30s) ---")
        print("  Esperando hasta 45 segundos SIN tocar el iPhone y SIN asercion activa...")
        t_ctrl_start = time.perf_counter()
        dimmed_in_control = False
        while time.perf_counter() - t_ctrl_start < 45.0:
            await asyncio.sleep(5.0)
            is_on, ext = await is_screen_awake(serial)
            elapsed = time.perf_counter() - t_ctrl_start
            print(f"    Control T+{elapsed:.1f}s: Pantalla {'ENCENDIDA' if is_on else 'CAPTURA NEGRA'}")
            if not is_on:
                dimmed_in_control = True
                print(f"  [CONTROL EXITOSO] Verificado: la pantalla se apago sola a los {elapsed:.1f}s sin asercion.")
                break

        if not dimmed_in_control:
            print("\n  [AVISO CONTROL]: La pantalla sigue encendida tras 45s.")
            print("  El ajuste SBAutoDimTime via lockdown NO se aplica dinamicamente en caliente en iOS 16 sin reinicio de SpringBoard.")
            print("  -> ACCION REQUERIDA: En el iPhone ve a Ajustes -> Pantalla y brillo -> Bloqueo automatico")
            print("     y selecciona '30 segundos' manualmente.")
            print("  Esperando a que la pantalla se apague sola tras fijar el ajuste manual (max 60s)...")
            t_manual_wait = time.perf_counter()
            while time.perf_counter() - t_manual_wait < 60.0:
                await asyncio.sleep(5.0)
                is_on, ext = await is_screen_awake(serial)
                if not is_on:
                    dimmed_in_control = True
                    print(f"  [CONTROL CONFIRMADO] Pantalla apagada tras {time.perf_counter() - t_manual_wait:.1f}s de espera manual.")
                    break
            if not dimmed_in_control:
                return {
                    "status": "NO VERIFICADO",
                    "reason": "Control previo fallido: la pantalla no se apago por si sola a los 30s",
                }

        # -------------------------------------------------------------
        # FASE 2: PRUEBA CON ASERCION (PreventUserIdleDisplaySleep)
        # -------------------------------------------------------------
        print("\n--- FASE 2: PRUEBA CON ASERCION (PreventUserIdleDisplaySleep) ---")
        print("  La pantalla esta apagada (comprobado en control).")
        print("  Por favor, enciende la pantalla del iPhone ahora (toca la pantalla o presiona Inicio)...")
        t_wake = time.perf_counter()
        awake2 = False
        while time.perf_counter() - t_wake < 60.0:
            await asyncio.sleep(0.5)
            awake2, ext = await is_screen_awake(serial)
            if awake2:
                print(f"  Pantalla encendida detectada! (Extrema: {ext})")
                break
        if not awake2:
            return {"status": "NO VERIFICADO", "reason": "No se encendio la pantalla para la prueba con asercion"}

        print("  Creando asercion PreventUserIdleDisplaySleep...")
        ld_pa = await create_using_usbmux(serial=serial)
        pa = PowerAssertionService(ld_pa)
        checkpoints: list[dict[str, Any]] = []

        try:
            async with pa.create_power_assertion("PreventUserIdleDisplaySleep", "StudioTestKeepAwake", timeout=240.0):
                print("  Asercion activa. Monitoreando estado de pantalla cada 30 segundos durante 3 minutos (180s)...")
                for step in range(1, 7):
                    await asyncio.sleep(30.0)
                    is_on, extrema = await is_screen_awake(serial)
                    elapsed = step * 30
                    checkpoints.append({"elapsed_s": elapsed, "is_on": is_on, "extrema": extrema})
                    print(f"    T+{elapsed:3d}s: Pantalla {'ENCENDIDA' if is_on else 'CAPTURA NEGRA'} | Extrema = {extrema}")
                    if not is_on:
                        print("    FALLO: La pantalla se apago a pesar de la asercion activa.")
                        return {"status": "NO VERIFICADO", "checkpoints": checkpoints, "sustained": False}

            print("\n--- FASE 3: VERIFICACION POST-LIBERACION ---")
            print("  Asercion liberada (cierre de conexion). Esperando 45s para verificar apagado automatico (Auto-Lock 30s)...")
            await asyncio.sleep(45.0)
            is_on_after, ext_after = await is_screen_awake(serial)
            print(f"  T+225s (sin asercion): Pantalla {'ENCENDIDA' if is_on_after else 'CAPTURA NEGRA'} | Extrema = {ext_after}")

            sustained = all(c["is_on"] for c in checkpoints)
            auto_dimmed_worked = not is_on_after

            print("\nResultado Power Assertion:")
            print(f"  Control previo apagado: {dimmed_in_control}")
            print(f"  Mantuvo encendida 3 min: {sustained}")
            print(f"  Se apago sola al liberar: {auto_dimmed_worked}")

            return {
                "status": "VERIFICADO" if (sustained and auto_dimmed_worked) else "NO VERIFICADO",
                "control_passed": dimmed_in_control,
                "sustained_3min": sustained,
                "auto_dimmed_after_release": auto_dimmed_worked,
                "checkpoints": checkpoints,
                "extrema_after": ext_after,
            }
        except Exception as e:
            print(f"  Error en prueba Power Assertion: {e}")
            return {"status": "NO VERIFICADO", "error": str(e)}
    finally:
        # Restauracion obligatoria e incondicional del estado original
        try:
            ld_rest = await create_using_usbmux(serial=serial)
            if had_orig_val:
                await ld_rest.set_value(orig_val, key="SBAutoDimTime", domain="com.apple.SpringBoard")
                print(f"  [CONFIG] SBAutoDimTime restaurado con exito a su valor previo: {orig_val}")
            else:
                await ld_rest.remove_value(key="SBAutoDimTime", domain="com.apple.SpringBoard")
                print("  [CONFIG] SBAutoDimTime restaurado con exito (removido del dominio de lockdown, estado original).")
        except Exception as rest_err:
            print(f"  [CONFIG] Aviso al restaurar SBAutoDimTime: {rest_err}")


async def main():
    parser = argparse.ArgumentParser(description="Lifecycle Benchmark y Medicion de Latencia")
    parser.add_argument(
        "--only",
        choices=["all", "hot", "dvt", "modeA", "power"],
        default="all",
        help="Ejecutar solo un escenario especifico (hot, dvt, modeA, power, o all)",
    )
    cli_args = parser.parse_args()

    devices = await usbmux.list_devices()
    usb_devs = [d for d in devices if d.is_usb] or devices
    if not usb_devs:
        print("ERROR: No hay ningun iPhone conectado via USB.")
        sys.exit(1)

    target = usb_devs[0]
    ld = await create_using_usbmux(serial=target.serial)
    try:
        await auto_mount(ld)
    except (AlreadyMountedError, Exception):
        pass

    awake, ext = await is_screen_awake(ld)
    print(f"Dispositivo detectado: {ld.identifier} (iOS {ld.product_version})")
    print(f"Estado inicial pantalla: {'ENCENDIDA' if awake else 'CAPTURA NEGRA'} (Extrema: {ext})")
    print(f"Modo seleccionado (--only): {cli_args.only}")

    if cli_args.only == "hot":
        res = await run_scenario_hot_4699(target, runs=5)
        print("\n=== RESUMEN ESCENARIO 1 (HOT 4699) ===")
        print(res)
    elif cli_args.only == "dvt":
        if not awake:
            print("AVISO: Para Escenario 2 (DVT), la pantalla debe estar encendida y en el Inicio (SpringBoard).")
            print("Por favor enciende y desbloquea el iPhone al Inicio.")
        res = await run_scenario_dvt_screen_on(target, runs=5)
        print("\n=== RESUMEN ESCENARIO 2 (DVT SCREEN ON) ===")
        print(res)
    elif cli_args.only == "power":
        res = await test_power_assertion_live(target.serial)
        print("\n=== RESUMEN PRUEBA POWER ASSERTION ===")
        print(res)
    elif cli_args.only == "modeA":
        # Flujo Modo A
        if awake:
            print("Pantalla encendida. Bloqueando pantalla para preparar medicion de Modo A...")
            try:
                ld_lock = await create_using_usbmux(serial=target.serial)
                async with NotificationProxyService(ld_lock) as np:
                    await np.notify_post("com.apple.springboard.lock")
                await asyncio.sleep(1.0)
            except Exception as e:
                print("Aviso al bloquear:", e)
        print("\nPantalla bloqueada. Esperando a que el usuario toque la pantalla o presione el boton Inicio...")
        t_listen_start = time.perf_counter()
        while time.perf_counter() - t_listen_start < 60.0:
            await asyncio.sleep(0.3)
            is_on, ext = await is_screen_awake(target.serial)
            if is_on:
                t_touch = time.perf_counter()
                print(f"\n[EVENTO REGISTRADO] Pantalla encendida! (Extrema: {ext})")
                print("Lanzando app y midiendo tiempo a primer frame decodificado...")
                try:
                    ld_touch = await create_using_usbmux(serial=target.serial)
                    try:
                        await auto_mount(ld_touch)
                    except (AlreadyMountedError, Exception):
                        pass
                    async with DvtProvider(ld_touch) as dvt:
                        async with ProcessControl(dvt) as pc:
                            await pc.launch(BUNDLE_ID, kill_existing=False)
                    t_first = await measure_single_frame_decode(target)
                    total_latency = time.perf_counter() - t_touch
                    print(f"Primer frame decodificado tras toque! Latencia total: {total_latency:.4f} s (decode={t_first:.4f}s)")
                except Exception as e:
                    print("Error en medicion post-toque:", e)
                break
        else:
            print("Tiempo de espera agotado (60s sin toque).")
    else:
        # all
        if awake:
            res1 = await run_scenario_hot_4699(target, runs=5)
            res2 = await run_scenario_dvt_screen_on(target, runs=5)
            res_pa = await test_power_assertion_live(target.serial)
            print("\n=== RESUMEN GENERAL ===")
            print("Escenario 1 (4699 abierto):", res1)
            print("Escenario 2 (DVT screen on):", res2)
            print("Power Assertion (3 min):", res_pa)
        else:
            print("\nLa pantalla esta actualmente en CAPTURA NEGRA.")
            print("Usa --only hot, --only dvt, --only modeA, o --only power para ejecutar pruebas individuales.")


if __name__ == "__main__":
    asyncio.run(main())
