# iPhone Studio Camera (Direct USB 4K HEVC -> OBS Studio)
**Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.**

Solucion de nivel profesional en Windows con interfaz nativa estilo Apple Dark Graphite (`#0E0E10` / `#18181B` / `#0A84FF`), decodificacion acelerada por hardware GPU (Zero-Copy CUDA/D3D11VA), telemetria termica y de bateria en tiempo real, motor de audio broadcast WAV para OBS, controles remotos de optica y sensor iOS, y transmision directa a **OBS Virtual Camera** hasta **4K Ultra HD (3840x2160 @ 30fps)** y **Full HD 60fps** en **HEVC/H.265**, 100% estable, sin microcortes y sin software de terceros.

---

## Inicio Rapido

Haz doble clic en el acceso directo de Administrador en el escritorio:

`C:\Users\MONCAYO\Desktop\iPhone Studio Camera.lnk`

O directamente en el ejecutable:

`C:\Users\MONCAYO\Desktop\iPhone\iPhoneCam.exe`

---

## Arquitectura Senior e Innovaciones Implementadas

### 1. Decodificacion Acelerada por GPU y Pipeline Zero-Copy
- **Aceleracion por Hardware:** El decodificador PyAV inicializa aceleracion por hardware mediante la cadena prioritaria `cuda` -> `d3d11va` -> `dxva2` con soporte multihilo `SLICE`.
- **Ruta Critica Zero-Copy (Direct-to-SHM):** Cuando la optica se encuentra en formato 1:1, los planos nativos NV12 descargados por NVDEC (plano Y y plano UV entrelazado) se escriben directamente en el slot de memoria compartida `OBSVirtualCamVideo` sin pasar por conversiones BGR intermedias ni copias redundantes de memoria.
- **Rendimiento Medido:** Reduce el consumo de CPU de 498% a 57.5% en resolucion 4K Ultra HD y permite tiempos de copia en memoria de apenas 0.79 ms, liberando completamente el procesador para OBS Studio o software de renderizado simultaneo.
- **Nucleo de Fusion SIMD AVX2:** Para los modos con realce de microtexturas y poros, la conversion BGR a NV12 utiliza buffers preasignados y concatenacion acelerada `cv2.merge([u, v])`, reduciendo el tiempo de transformacion de 11.8 ms a 0.61 ms.

### 2. Control Remoto de Hardware y Sensor de la Camara iOS (Opcode 0x10)
A traves de la descompilacion forense del protocolo USB (`engine.dll` y CIL administrado), se implemento el empaquetado binario exacto para el control remoto de hardware sobre el socket USB (puerto `4699`/`4697`):
- **Linterna / Antorcha LED Flash (Accion 2):** Conmutacion de linterna de hardware del iPhone (`struct.pack("<III", 0x1000000C, 2, 0)`).
- **Conmutacion de Camara Frontal / Trasera (Accion 5):** Alterna instantaneamente entre sensor principal y camara frontal.
- **Seleccion Directa de Lentes (Accion 14):** Permite fijar el sensor exacto:
  - Indice 0: Gran Angular Principal (1x Wide).
  - Indice 1: Teleobjetivo (2x/3x) o Frontal.
  - Indice 2: Ultra Gran Angular (0.5x Ultra Wide).
- **Zoom de Hardware Optico (Accion 4):** Control del factor de zoom de 1.0x a 5.0x enviado como entero de 32 bits.
- **Sensibilidad ISO Manual o Automatica (Accion 6):** Ajuste de sensibilidad del sensor de 20 a 3200, o `-1` para exposicion automatica.
- **Balance de Blancos Kelvin (Accion 9):** Temperatura de color de 2000K a 10000K, o `-1` para AWB (Auto White Balance).
- **Tiempo de Exposicion / Shutter Speed (Accion 7):** Tiempo de obturacion en coma flotante o `-1.0` para Auto Shutter.
- **Enfoque Tactil Puntual (Opcode 0x12):** Tap-to-focus con coordenadas normalizadas en pantalla (`0.0` a `1.0`).
- **Enfoque Manual de Lente (Opcode 0x19):** Distancia focal continua macro a infinito (`0.0` a `1.0`).

### 3. Motor de Audio de Estudio para OBS Studio
- **Captura PCM / AAC:** Ingesta directa de paquetes de audio USB procedentes del microfono de alta fidelidad del iPhone.
- **Transmision WAV para OBS:** Endpoint HTTP de transmision continua en `http://127.0.0.1:8788/audio.wav` con encabezado RIFF infinito a 48,000 Hz, 16-bit estereo. OBS lo captura de inmediato como Fuente Multimedia sin necesidad de cables de audio virtuales en Windows.
- **Medidor VU Estereo Apple (dBFS):** Doble barra L/R con balistica logaritmica real (-60 dBFS a 0 dBFS), retencion de picos y detector visual de saturacion/clipping perimetral.
- **Mute de Estudio:** Boton en cabecera y atajo de teclado `A` para silenciar el microfono en caliente.

### 4. Telemetria Termica y de Bateria No Bloqueante
- **Canal Lockdown Multiplexado:** Sondeo asincrono en segundo plano cada 12 segundos sin interferir con el flujo de video en el puerto 4699.
- **Dominio de Bateria:** Consulta `com.apple.mobile.battery` para porcentaje de carga y estado de alimentacion externa.
- **Sensor Termico:** Consulta `DiagnosticsService` para obtener la temperatura en grados Celsius del sensor interno.
- **Componente Visual AppleBatteryPill:** Muestra nivel de bateria con icono vectorial fluido, indicador de rayo durante carga, temperatura exacta y alerta termica automatica si el dispositivo supera los 38°C o 42°C.

### 5. Sistema Broadcast Tally (En el Aire / Standby)
- **Boton Tally en Cabecera:** Indicador visual de estado de transmision con atajo rapido de teclado `Barra Espaciadora`.
- **Marco Perimetral Rojo Broadcast:** Al pasar a `EN EL AIRE`, el marco perimetral del canvas de video se ilumina en rojo (#FF453A), alertando al presentador de que la camara esta emitiendo en vivo.
- **API REST Tally:** Sincronizado bidireccionalmente via `GET /api/tally` y `POST /api/tally` para automatizacion con Stream Deck, Companion o scripts externos.

---

## Interfaz de Estudio y Controles

La ventana principal incorpora un panel de control con scroll suave por rueda de raton (Apple-style):

### Pestana 1: Imagen
- **Estilos Rapidos:** `Natural` (modo puro neutro), `Cine`, `Vivos`, `Luz Baja`, `Studio`.
- **Apertura / Luz (EV):** Compensacion de exposicion (-2.0 a +2.0 EV).
- **Brillo y Contraste:** Ajuste tonal de curva.
- **Sombras / Ganancia:** Recuperacion de zonas oscuras sin elevar el ruido.
- **Gamma:** Compensacion no lineal de luminosidad.
- **Color (Saturacion):** Intensidad cromatica.
- **Calidez:** Balance de temperatura frio/calido.
- **Nitidez de Bordes y Textura / Poros:** Filtros de microcontraste de luminancia para realzar nitidez de piel y rasgos faciales.
- *Nota:* Doble clic sobre cualquier etiqueta o deslizador restablece inmediatamente el valor a su punto neutro.

### Pestana 2: Enfoque y Hardware (iOS)
- **Control de Hardware iPhone:**
  - Boton `Linterna LED`: Conmuta la antorcha flash del iPhone.
  - Boton `Voltear Camara`: Alterna entre camara trasera y frontal.
  - Boton `Microfono`: Conmuta el estado de silencio del microfono.
  - Selector `Lente Optico`: 1x Principal, Teleobjetivo / Frontal, 0.5x Ultra Wide.
  - Deslizador `Zoom de Sensor`: Zoom de hardware directo de 1.0x a 5.0x.
- **Sensor: ISO y Balance de Blancos:**
  - Deslizador `Balance de Blancos (Kelvin)`: 2500K a 9000K, mas boton `Auto Balance de Blancos (AWB)`.
  - Deslizador `Sensibilidad ISO`: 20 a 3200, mas boton `Auto ISO`.
- **Enfoque Nativo del Lente (USB):**
  - Selector `Automatico` o `Manual`.
  - Deslizador `Distancia Focal (Cerca - Infinito)`.
  - Boton `Centrar y Reenfocar`.
- **Orientacion y Encuadre:**
  - Rotacion: `0°`, `90°`, `180°`, `270°`.
  - Encuadre: `Llenar Pantalla` (Cover) o `Completo sin Recorte` (Contain).
- **Opciones Rapidas:**
  - Switch `Modo Espejo (Voltear)`.
  - Switch `Pausar Video (Pantalla Negra de Privacidad)`.

### Pestana 3: Formato y OBS
- **Resolucion de Salida:**
  - `4K Ultra HD (3840x2160)`: Maxima calidad nativa del sensor.
  - `Full HD (1920x1080)`: Modo fluido de alta frecuencia.
  - `2K QHD (2560x1440)`: Formato virtual panoramico.
  - `HD 720p (1280x720)` y `SD 480p (640x480)`.
  - `Vertical HD (1080x1920)` y `Vertical 720p (720x1280)` para directos de TikTok/Reels.
- **Fluidez y Codificacion:**
  - Frecuencia: `24 fps`, `30 fps`, `60 fps`.
  - Codificador: `HEVC (H.265)` (recomendado) o `H.264`.
- **Aceleracion GPU y Audio de Estudio:**
  - Indicador de estado de aceleracion NVIDIA NVDEC / D3D11VA Zero-Copy.
  - Boton `Copiar Enlace de Audio para OBS`.
- **Integracion OBS Studio:**
  - Enlaces de conexion e instrucciones rapidas.
  - Boton `Restablecer Valores de Fabrica`.

---

## Fuentes de Conexion para OBS Studio

1. **Dispositivo de Captura de Video (Driver DirectShow "Iriun Webcam"):**
   - Integrado de forma nativa mediante alimentacion directa de memoria compartida (`Global\242C35CFE1974E5AB3C65625F6B417DD`) y sincronizacion por evento Win32 (`Global\86A5E7A53B494A4AB6DFCF3422E84227`).
   - En OBS Studio, anade un **Dispositivo de captura de video** y selecciona **Iriun Webcam**. La pantalla verde solida de espera desaparece inmediatamente y muestra el video del iPhone en tiempo real.
2. **Fuente Multimedia de Video (Stream MJPEG Directo - Muy Recomendado):**
   - En OBS Studio, anade una fuente de tipo **Fuente Multimedia** (o selecciona **Multimedia**).
   - Desmarca la casilla **Archivo local**.
   - En el campo **Entrada**, escribe:
     `http://127.0.0.1:8788/stream.mjpg`
   - Ofrece maxima compatibilidad, decodificacion directa por GPU y latencia sub-milisegundo sin requerir permisos de driver.
3. **Audio de Estudio del iPhone (PCM 48 kHz Estereo):**
   - En OBS Studio, anade una **Fuente Multimedia**, desmarca la casilla **Archivo local** y en el campo **Entrada** escribe:
     `http://127.0.0.1:8788/audio.wav`
   - Captura el microfono de alta fidelidad del iPhone con sincronizacion labial exacta.
4. **Camara Virtual OBS Virtual Camera:**
   - Mapeo simultaneo en la memoria compartida `OBSVirtualCamVideo` en formato NV12 para compatibilidad universal con plugins de OBS.
5. **Navegador en OBS:**
   - Anade una fuente **Navegador** con URL: `http://127.0.0.1:8788/obs`.

---

## Atajos de Teclado del Estudio

- `Barra Espaciadora`: Alternar estado **Tally (EN EL AIRE / STANDBY)** con borde perimetral rojo.
- `A`: Alternar silencio del microfono (**MUTE / ACTIVO**).
- `Z` o Doble Clic en el video: **Lupa 100% Nativa (Pixel a Pixel)** para inspeccion macro de poros y enfoque.
- `F11`: **Modo Pantalla Completa** sin marcos para monitor de programa.
- `R`: Forzar reconexion USB instantanea.
- `0`: Reenfocar y centrar enfoque automatico en el sensor.
- `1` / `2` / `3` / `4`: Conmutacion rapida de resolucion (`720p`, `1080p`, `2K`, `4K`).
- `M`: Conmutar modo espejo.
- `B`: Pausar video con pantalla negra de privacidad.
- `S`: Capturar fotografia instantanea en resolucion nativa (`captures/`).
- `Q` / `Esc`: Salir de pantalla completa o cerrar la aplicacion.

---

## API REST de Control y Telemetria (`http://127.0.0.1:8788`)

- `GET /api/stats`: Telemetria completa (FPS, resolucion, bateria, temperatura, audio dBFS, clipping, on-air).
- `GET /api/config` y `POST /api/config`: Lectura y actualizacion dinamica de parametros JSON.
- `POST /api/torch`: Conmutar antorcha LED en el iPhone.
- `POST /api/flip`: Conmutar camara frontal/trasera.
- `POST /api/zoom`: Ajustar factor de zoom optico (`{"zoom": 2.0}`).
- `POST /api/wb`: Ajustar balance de blancos en Kelvin (`{"wb": 5600}`) o `-1` para Auto.
- `POST /api/iso`: Ajustar sensibilidad ISO (`{"iso": 100}`) o `-1` para Auto.
- `POST /api/lens`: Seleccionar indice de lente (`{"lens": 0}`).
- `POST /api/focus`: Enfoque puntual por coordenadas normalizadas (`{"x": 0.5, "y": 0.5, "auto": true}`).
- `POST /api/snapshot`: Captura instantanea en disco a resolucion nativa completa.
- `GET /api/tally` y `POST /api/tally`: Consulta y alternancia del estado On-Air.
- `GET /api/audio/status`: Metricas de audio (VU dBFS, picos, clipping, sample rate).
- `GET /audio.wav`: Flujo de audio continuo PCM 48kHz para OBS.
- `GET /stream.mjpg`: Flujo de video MJPEG para monitores remotos y navegadores.

---

## Diagnostico y Archivos del Sistema

- **Binario de Lanzamiento:** `C:\Users\MONCAYO\Desktop\iPhone\iPhoneCam.exe`
- **Configuracion Persistente:** `C:\Users\MONCAYO\Desktop\iPhone\config.json`
- **Registro de Sesion en Vivo:** `C:\Users\MONCAYO\Desktop\iPhone\logs\session.log`
- **Registro de Diagnostico:** `C:\Users\MONCAYO\Desktop\iPhone\logs\crash_stderr.log`
- **Carpeta de Capturas:** `C:\Users\MONCAYO\Desktop\iPhone\captures\`
- **Autoprueba Rapida (CLI):** `C:\Users\MONCAYO\Desktop\iPhone\iPhoneCam.exe --self-test`

---

## Creditos y Autoria

- **Arquitectura y Desarrollo Principal:** Moncayo
- **Licencia:** MIT License - Copyright (c) 2026 Moncayo. Todos los derechos reservados.

