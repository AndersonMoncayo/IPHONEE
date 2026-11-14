import asyncio
import threading
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from webcam_core import FrameRelayState, try_connect_usb_device

class DummySink:
    def __init__(self):
        self.width = 2560
        self.height = 1440
        self.fps = 60
    def close(self): pass

def test_manual_reconnect():
    cfg = {"width": 2560, "height": 1440, "fps": 60, "codec": "hevc"}
    state = FrameRelayState(sink=DummySink(), initial_cfg=cfg, qr_url=None)
    
    print("Estado inicial:", state.status_message)
    
    # Simular llamada a request_usb_reconnect
    print("Disparando request_usb_reconnect()...")
    state.request_usb_reconnect()
    print("Estado tras request_usb_reconnect():", state.status_message)
    assert "Reiniciando enlace USB" in state.status_message
    assert state.usb_force_reconnect_event.is_set()
    assert state.usb_reconnect_trigger.is_set()
    print("Test request_usb_reconnect exitoso.")

if __name__ == "__main__":
    test_manual_reconnect()
