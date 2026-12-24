# iPhone Studio Camera Pro - Aplicacion Nativa iOS
**Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.**

Aplicacion nativa SwiftUI/AVFoundation/VideoToolbox para iPhone (iOS 15.0+, compatible desde chip A11 / iPhone 8 hasta modelos Pro recientes con deteccion dinamica automatica).

---

## Que Incluye la Version 3.0 (Cinema Pro On-Device + USB Wire-Compatible)

1. **Grabacion Directa en el Celular (`Sources/Recorder/CinemaRecorder.swift`)**:
   - Graba con `AVAssetWriter` totalmente desacoplado de la conexion USB (no se corta aunque se desconecte el cable).
   - Codec **HEVC** de alto bitrate: `4K 60` (`85 Mbps`), `4K 30` (`70 Mbps`), `4K 24` (`60 Mbps`), `1080p 120` (`65 Mbps`), `1080p 60` (`50 Mbps`).
   - Audio **Linear PCM 48 kHz estereo 16-bit** sin perdida.
   - Etiquetado de color **Display P3** (`P3_D65`) y deteccion dinamica **10-bit** (`HEVC_Main10_AutoLevel`) cuando el hardware lo soporta, con fallback automatico a **8-bit Main** en iPhone 8 (A11).
   - Guardado automatico en la fototeca del iPhone (Fotos).
2. **Captura Fotografica RAW DNG 12-bit + HEIF (`Sources/Camera/CameraEngine.swift`)**:
   - Usa `AVCapturePhotoOutput` con formato Bayer RAW nativo (`availableRawPhotoPixelFormatTypes`) para editar rango dinamico en Lightroom/Capture One sin el procesado agresivo por defecto de iOS.
3. **Controles Manuales Estilo Sony Cinema Pro (`Sources/ContentView.swift`)**:
   - Regla de obturador **180 grados** automatica segun FPS (`1/48`, `1/60`, `1/120`, `1/240`).
   - Control manual de **ISO**, **Compensacion EV**, **Balance de Blancos en Kelvin + Tint**, **Distancia Focal manual** y **AF Lock**.
   - Estabilizacion de video con seleccion automatica: `.cinematicExtended` -> `.cinematic` -> `.standard`.
   - **Modo Blackout (`OLED OFF`)**: apaga visualmente la pantalla con doble toque para despertar, reduciendo calor y consumo mientras graba o transmite por USB.
   - Telemetria termica en tiempo real (`Nominal`, `Tibio`, `Alto`, `Critico`).
4. **Stream USB Wire-Compatible (`Sources/Encoder/VideoEncoder.swift` + `Sources/Network/UsbProtocolServer.swift`)**:
   - Salida **Annex-B (`00 00 00 01`)** real con inyeccion automatica de **VPS/SPS/PPS** en cada keyframe IDR.
   - **Cero B-frames** (`kVTCompressionPropertyKey_AllowFrameReordering = false`) para latencia minima en PC.
   - Framing 100% compatible con `engine/webcam_core.py`: cabecera little-endian `(opcode << 24) | total_len` (`0x0A` capacidades, `0x08` video, `0x07` audio PCM, `0x03/0x04` keepalive, `0x09` clock, `0x0B` formato, `0x10` botones hardware, `0x12` enfoque tactil, `0x19` enfoque manual).

---

## Limites Fisicos Reales del iPhone 8 (A11 Bionic, iOS 16.7.16)

- Sensor fisico: 12 MP 1/3", apertura f/1.8, lente 28 mm eq.
- Maximos nativos soportados: **4K @ 60 fps**, **1080p @ 240 fps**, color ancho **Display P3**, foto **Bayer RAW DNG 12-bit**.
- **Apple Log / ProRes / 10-bit 4:2:2**: NO existen en el ASIC del chip A11 (y Blackmagic Camera de App Store exige A12+). En `iPhoneStudioCam` se detectan dinamicamente para activarse automaticamente si instalas la app en un iPhone mas reciente.

---

## Como Compilar e Instalar desde Windows (Sin Mac)

1. **GitHub Actions (IPA sin firma automatico)**:
   - Sube el repositorio a GitHub y ejecuta el workflow `.github/workflows/build-ios-ipa.yml` (`Build iOS IPA (Unsigned)`).
   - Descarga el artefacto `iPhoneStudioCam-ipa` (`iPhoneStudioCam.ipa`).
2. **Sideload en el iPhone**:
   - Arrastra `iPhoneStudioCam.ipa` en **Sideloadly** (Windows) o **AltStore**, firma con tu Apple ID gratuito e instala por USB.
   - Alternativa CLI incluida:
     ```powershell
     python ios/install_helper.py --install ruta/a/iPhoneStudioCam.ipa
     ```
3. **Xcode (en macOS)**:
   - Instala XcodeGen (`brew install xcodegen`), ejecuta `xcodegen generate` dentro de `ios/iPhoneStudioCam/`, abre `iPhoneStudioCam.xcodeproj`, asigna tu Team y presiona `Cmd + R`.

---

## Permisos Requeridos (`Resources/Info.plist`)

| Clave | Proposito |
| :--- | :--- |
| `NSCameraUsageDescription` | Captura de video 4K Display P3 y foto RAW DNG. |
| `NSMicrophoneUsageDescription` | Captura de audio PCM estereo 48 kHz. |
| `NSLocalNetworkUsageDescription` | Canal TCP multiplexado por USB (`4699`). |
| `NSPhotoLibraryAddUsageDescription` | Guardado de videos HEVC Pro y fotos RAW DNG en Fotos. |
| `NSPhotoLibraryUsageDescription` | Acceso de escritura a la fototeca para clips Cinema Pro. |
