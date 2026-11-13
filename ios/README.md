# iPhone Studio Camera - Aplicacion iOS
**Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.**

Este directorio contiene los recursos, utilidades de instalacion y codigo fuente nativo de la aplicacion de camara para iPhone (iOS 15.0 o superior).

---

## Metodos de Instalacion en el iPhone

Tienes 3 opciones para disponer de la camara en tu dispositivo iOS:

### Opcion 1: Descarga Directa desde App Store (Recomendada)
La forma mas rapida y sin necesidad de certificados de desarrollo:
1. Abre App Store en tu iPhone.
2. Busca e instala la aplicacion **Iriun Webcam**:
   - Enlace oficial: [App Store - Iriun Webcam](https://apps.apple.com/app/iriun-webcam-for-pc-and-mac/id1439303579)
3. Concede los permisos solicitados de **Camara**, **Microfono** y **Red Local**.
4. Conecta el cable USB a la computadora. Nuestro motor `iPhoneCam.exe` detectara la conexion en 0.2 segundos e iniciara la transmision automaticamente.

---

### Opcion 2: Instalacion Directa de Archivo IPA (Sideloading)
Si prefieres instalar un archivo `.ipa` sin pasar por la App Store:

#### Herramientas recomendadas:
- **Sideloadly (Windows/Mac):** Arrastra el archivo `.ipa`, ingresa tu Apple ID y haz clic en Start.
- **AltStore / TrollStore (iOS):** Carga el archivo `.ipa` directamente en el dispositivo.
- **CLI USB Directo:** Utiliza el script incluido en este repositorio:
  ```powershell
  python ios/install_helper.py --install ruta/a/tu_app.ipa
  ```

---

### Opcion 3: Compilacion Nativa con Xcode (Proyecto Open Source)
Para desarrolladores que desean compilar el codigo fuente nativo en macOS:
1. Abre la carpeta `ios/iPhoneStudioCam` en Xcode.
2. En la pestana **Signing & Capabilities**, selecciona tu **Team** de desarrollo de Apple (cuenta personal gratuita o de pago).
3. Conecta tu iPhone por cable USB o Wi-Fi.
4. Selecciona tu dispositivo como destino y presiona **Cmd + R** (Run).

---

## Arquitectura del Protocolo USB (Puerto 4699 / 4697)

La aplicacion iOS se comunica con el motor de escritorio a traves de un canal TCP multiplexado por USB mediante `usbmuxd`:

1. **Handshake Inicial (Opcode 0x0A):**
   - El cliente iOS anuncia las capacidades del sensor, resoluciones soportadas (480p, 720p, 1080p, 1440p, 4K) y frecuencias de cuadro (24, 30, 60 fps).
2. **Entrega de Video Acelerado por Hardware (Opcodes 0x01 / 0x02):**
   - Paquetes de video codificados en tiempo real con Apple VideoToolbox (`VTCompressionSession`) en **HEVC / H.265** o **H.264**.
   - Cada paquete transporta NAL units directas listas para alimentar el decodificador GPU NVDEC de la PC.
3. **Flujo de Audio de Estudio (Opcode 0x03):**
   - Bloques PCM a 48,000 Hz, 16 bits, estereo procedentes del microfono de alta fidelidad.
4. **Canal Bidireccional de Control de Hardware (Opcode 0x10):**
   - **Accion 2:** Linterna / Antorcha LED Flash (On/Off).
   - **Accion 4:** Factor de zoom optico (1.0x - 5.0x).
   - **Accion 5:** Alternar camara frontal o trasera.
   - **Accion 6:** Sensibilidad ISO (20 a 3200, o auto).
   - **Accion 7:** Velocidad de obturacion (Shutter Speed).
   - **Accion 9:** Balance de blancos (Kelvin 2500K a 9000K, o AWB).
   - **Accion 14:** Seleccion directa de sensor (Gran Angular, Teleobjetivo, Ultra Gran Angular).
5. **Enfoque Tactil y Manual (Opcodes 0x12 y 0x19):**
   - `0x12`: Tap-to-focus con coordenadas de pantalla normalizadas.
   - `0x19`: Control milimetrico de distancia focal (Macro a Infinito).

---

## Permisos de Seguridad Requeridos (Info.plist)

| Clave | Proposito |
| :--- | :--- |
| `NSCameraUsageDescription` | Permite la captura de video en 4K Ultra HD del sensor. |
| `NSMicrophoneUsageDescription` | Permite la captura de audio PCM broadcast a 48 kHz. |
| `NSLocalNetworkUsageDescription` | Necesario para la comunicacion por sockets locales con la PC. |
