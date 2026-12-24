#!/usr/bin/env python3
"""
iPhone Studio Camera - iOS Installation & Diagnostic Helper CLI
Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.
Lead Architect: Moncayo
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any

try:
    from pymobiledevice3 import usbmux
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.installation_proxy import InstallationProxyService
except ImportError:
    print("[ERROR] pymobiledevice3 no esta instalado en este entorno.")
    print("Ejecuta: pip install pymobiledevice3")
    sys.exit(1)


TARGET_BUNDLE_IDS = ("com.studio.iphonestudiocam", "iriun.usb.webcam")


async def list_connected_devices() -> list[Any]:
    devices = await usbmux.list_devices()
    return [d for d in devices if getattr(d, "connection_type", "") == "USB"]


async def inspect_device(serial: str | None = None) -> None:
    print("=" * 60)
    print("iPhone Studio Camera - Diagnostico de Dispositivo USB")
    print("=" * 60)

    devices = await list_connected_devices()
    if not devices:
        print("[AVISO] No se detecto ningun iPhone conectado por cable USB.")
        print("Asegurate de desbloquear la pantalla y pulsar 'Confiar en esta computadora'.")
        return

    target = devices[0] if serial is None else next((d for d in devices if d.serial == serial), None)
    if not target:
        print(f"[ERROR] Dispositivo con serial {serial} no encontrado.")
        return

    print(f"[INFO] Dispositivo conectado: devid={target.devid} serial={target.serial}")

    try:
        ld = await create_using_usbmux(serial=target.serial)
        dev_name = await ld.get_value(key="DeviceName") or "iPhone"
        ios_ver = await ld.get_value(key="ProductVersion") or "Desconocida"
        model = await ld.get_value(key="ProductType") or "Desconocido"

        print(f"[INFO] Nombre: {dev_name}")
        print(f"[INFO] Modelo: {model}")
        print(f"[INFO] Version iOS: {ios_ver}")

        ips = InstallationProxyService(ld)
        apps = await ips.get_apps(application_type="User", bundle_identifiers=list(TARGET_BUNDLE_IDS))

        found = [bid for bid in TARGET_BUNDLE_IDS if bid in apps]
        if found:
            for bid in found:
                app_info = apps[bid]
                ver = app_info.get("CFBundleShortVersionString", "N/A")
                build = app_info.get("CFBundleVersion", "N/A")
                name = app_info.get("CFBundleDisplayName") or app_info.get("CFBundleName") or bid
                print(f"[OK] Aplicacion instalada: {name} v{ver} (Build {build})")
                print(f"[OK] Bundle ID: {bid}")
            print(f"[PRIORIDAD] El motor PC usara automaticamente: {found[0]}")
            print("[ESTADO] Listo para transmitir a OBS Studio y grabar NVENC.")
        else:
            print(f"[AVISO] No se encontro ninguno de los bundles compatibles: {', '.join(TARGET_BUNDLE_IDS)}")
            print("Puedes instalar iPhoneStudioCam.ipa con Sideloadly/AltStore o mediante:")
            print("  python ios/install_helper.py --install <ruta_al_archivo.ipa>")
    except Exception as e:
        print(f"[ERROR] Fallo al consultar el dispositivo: {e}")


async def install_ipa(ipa_path: Path, serial: str | None = None) -> None:
    if not ipa_path.is_file():
        print(f"[ERROR] El archivo IPA no existe: {ipa_path}")
        return

    devices = await list_connected_devices()
    if not devices:
        print("[ERROR] No hay dispositivos iPhone conectados por USB.")
        return

    target = devices[0] if serial is None else next((d for d in devices if d.serial == serial), None)
    if not target:
        print(f"[ERROR] Dispositivo no encontrado: {serial}")
        return

    print(f"[INFO] Iniciando instalacion de {ipa_path.name} en {target.serial}...")
    try:
        ld = await create_using_usbmux(serial=target.serial)
        ips = InstallationProxyService(ld)
        await ips.install_from_local(str(ipa_path))
        print("[OK] Aplicacion instalada con exito en el iPhone.")
    except Exception as e:
        print(f"[ERROR] Error durante la instalacion del paquete IPA: {e}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Helper de instalacion y diagnostico iOS para iPhone Studio Camera")
    parser.add_argument("--status", action="store_true", help="Comprueba el estado de conexion y de la app en el iPhone")
    parser.add_argument("--install", type=Path, default=None, help="Ruta a un archivo .ipa para instalar via USB")
    parser.add_argument("--udid", type=str, default=None, help="UDID explicito si hay mas de un dispositivo")
    args = parser.parse_args()

    if args.install:
        asyncio.run(install_ipa(args.install, args.udid))
    else:
        asyncio.run(inspect_device(args.udid))


if __name__ == "__main__":
    main()
