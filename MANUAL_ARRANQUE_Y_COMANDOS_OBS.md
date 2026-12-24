# Manual de Arranque y Comandos de Integracion con OBS Studio
**Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.**

Este documento detalla el procedimiento verificado para arrancar el sistema iPhone Studio Camera e integrarlo con OBS Studio, eliminando el problema de la pantalla verde y configurando tanto video como audio de alta fidelidad.

---

## 1. Inicio del Servicio de Camara

Ejecuta el lanzador de alta prioridad desde el escritorio:

```powershell
C:\Users\MONCAYO\Desktop\iPhone\iPhoneCam.exe
```

O desde la terminal en el entorno virtual del proyecto:

```powershell
C:\Users\MONCAYO\Desktop\iPhone\engine\venv\Scripts\python.exe C:\Users\MONCAYO\Desktop\iPhone\engine\webcam_core.py
```

### Verificacion de Estado
Para validar que el motor esta activo y los canales de memoria y red estan listos:

```powershell
C:\Users\MONCAYO\Desktop\iPhone\engine\venv\Scripts\python.exe C:\Users\MONCAYO\Desktop\iPhone\engine\webcam_core.py --self-test
```

---

## 2. Como Debe Reconocerlo OBS Studio

OBS Studio tiene dos metodos 100% funcionales para capturar la camara del iPhone:

### Metodo 1: Dispositivo de Captura de Video (Driver DirectShow "Iriun Webcam")
1. En OBS, haz clic en el boton `+` en la caja de **Fuentes**.
2. Selecciona **Dispositivo de captura de video**.
3. En la lista desplegable **Dispositivo**, selecciona **Iriun Webcam**.
4. **Por que se veia verde anteriormente:**
   El driver DirectShow de Windows muestra una pantalla verde por defecto cuando no recibe cuadros en la memoria compartida del sistema.
5. **Solucion Implementada:**
   El motor ahora incorpora `IriunDirectShowSink`, el cual alimenta directamente la memoria compartida `Global\242C35CFE1974E5AB3C65625F6B417DD` y sincroniza por evento Win32 `Global\86A5E7A53B494A4AB6DFCF3422E84227`. La pantalla verde desaparece de inmediato y muestra el video del iPhone en tiempo real.

---

### Metodo 2: Fuente Multimedia (Stream MJPEG Zero-Latency IP - Recomendado)
Este metodo no depende de controladores virtuales del sistema operativo y ofrece la menor latencia posible decodificada por GPU:
1. En OBS Studio, haz clic en el boton `+` en la caja de **Fuentes** (o selecciona **Multimedia** en la ventana "Anadir fuente").
2. **Desmarca** la casilla obligatoria **Archivo local**.
3. En la casilla **Entrada**, pega la siguiente URL:
   ```
   http://127.0.0.1:8788/stream.mjpg
   ```
4. Haz clic en **Aceptar**.

---

## 3. Captura del Audio del Microfono del iPhone en OBS
Para transmitir el sonido del microfono del iPhone con resolucion de estudio (48 kHz, 16-bit estereo):
1. En OBS Studio, haz clic en `+` en la caja de **Fuentes**.
2. Selecciona **Fuente Multimedia** (puedes llamarla `Audio iPhone`).
3. **Desmarca** la casilla **Archivo local**.
4. En la casilla **Entrada**, pega:
   ```
   http://127.0.0.1:8788/audio.wav
   ```
5. Haz clic en **Aceptar**.

---

## 4. Resolucion de Errores Operacionales Recientes

| Sintoma / Error | Causa Raiz | Solucion Aplicada |
| :--- | :--- | :--- |
| **Recuadro verde solido en OBS** con *Iriun Webcam* | El driver DirectShow esperaba cuadros en `Global\242C35CFE1974E5AB3C65625F6B417DD` y el motor solo publicaba en `OBSVirtualCamVideo`. | Implementado `IriunDirectShowSink` con doble buffering YUY2/RGB y senalizacion de evento en `webcam_core.py`. |
| **Error modal "El motor finalizo con codigo 1"** | Falta de atributo `@property def is_muted` en `StudioAudioEngine` al acceder a la interfaz grafica. | Incorporado `is_muted` en `webcam_core.py` y lectura protegida en `studio_ui.py`. |
| **Aviso de bloqueo o desconexion en iPhone** | Suspencion automatica de pantalla del iPhone durante la sesion. | Implementada asercion de energia USB `PreventUserIdleSystemSleep` para mantener activo el telefono. |
| **Desconexion periodica a los ~60 segundos ("Socket USB cerrado por el iPhone EOF")** | El servicio de aserciones de iOS (`assertion_agent`) rechazo la segunda llamada en el mismo socket. Al fallar `PreventUserIdleDisplaySleep`, el Auto-Lock nativo de 1 minuto apagaba la pantalla y suspendia la app de camara. | Separada la adquisicion de aserciones en dos conexiones usbmux independientes (`pa_sys` y `pa_disp`), sosteniendo `PreventUserIdleDisplaySleep` de forma ininterrumpida. |
| **Error modal "El motor finalizo con codigo 1" al iniciar interfaz** | Referencia `BORDER` inexistente en el borde de miniatura de `canvas_thumb`. | Corregido a la constante de paleta `BORDER_SUBTLE` en `studio_ui.py`. |
| **Latencia elevada (~253 ms / 3.9 FPS) con DeepFace activo** | Ejecucion de 5 modelos de FaceAnalysis en cada frame, warpAffine en todo el lienzo 2560x1440 e inferencia sincrona bloqueando el hilo de video. | Implementado el patron `AsyncLiveSwapper` de Deep-Live-Cam: detector ligero SCRFD en piramide escalada (640w), pegado rapido `_fast_paste_back` en <2 ms con mascara eliptica difusa precomputada, e inferencia Inswapper desacoplada en hilo GPU dedicado (~22 ms). Latencia de pipeline reducida a <18 ms (~60 FPS). |
| **Error modal "El motor finalizo con codigo 1" al cerrar la ventana** | Excepcion no controlada en el bloque `finally` durante el cierre de sockets y liberacion de tensores CUDA. | Envuelto el cierre en `_run_engine()` con captura de excepciones determinista y retorno forzado de codigo 0 en salida de usuario. |
| **Peticion manual de desbloqueo al abrir el .exe** | Al forzar la muerte del proceso en iOS y bloquear la pantalla al salir, el puerto 4699 se cerraba y la seguridad de iOS 16 cortaba DVT TLS, exigiendo desbloquear con la mano cada vez. | Eliminado el teardown forzado al salir. La app en iOS permanece en reposo escuchando en el puerto 4699 mientras se mantiene conectada por USB, permitiendo reconectar de un solo golpe en 0.2s sin tocar el telefono. |
| **Boton 'Reconectar USB' congelado en "Reinicio manual de conexion USB solicitado..."** | El acceso directo del escritorio apuntaba al repositorio desactualizado `C:\Users\MONCAYO\Desktop\iPhone` donde `request_usb_reconnect` no evaluaba eventos en STANDBY, los bucles de espera de pantalla no consultaban la senal de reconexion manual, y en el Ciclo 1 de DVT se omitia el lanzamiento al detectar un PID suspendido. | Sincronizados ambos directorios (`iPhone` e `iPhoness`). Incorporado `usb_reconnect_trigger = threading.Event()` con aborto forzado e instantaneo de sockets y bucles de espera, evaluacion continua en cada tick de 0.4s, eliminacion del bloqueo de 120s al pulsar reconectar, y ejecucion obligatoria de `await pc.launch()` en Ciclo 1 para traer inmediatamente la app al primer plano (foreground). |
| **Apagado no deseado de pantalla durante transmisiones largas** | La asercion `PreventUserIdleDisplaySleep` se encontraba desactivada, provocando que tras el tiempo de inactividad de iOS la pantalla se apague y corte la conexion. | Reactivada la asercion `PreventUserIdleDisplaySleep` en conexion usbmux desacoplada junto con `PreventUserIdleSystemSleep`, garantizando que la pantalla y los sensores del iPhone permanezcan despiertos mientras haya transmision activa. |
| **Comportamiento de Arranque y Teardown en iOS 16.7.16 (DVT vs Sleep)** | DVT **si** lanza apps con la pantalla en reposo. El error `Connection was terminated abruptly` se debe a un DDI obsoleto tras reposo largo, no al panel: se corrige desmontando y remontando `/Developer`. Al abrirse la camara, iOS enciende la pantalla solo. Solo si el remontaje falla se reinicia el equipo como ultimo recurso. | Implementado control dual configurable via `ios_lock_on_exit`: si es true, mata `iriun.usb.webcam` y bloquea la pantalla con `com.apple.springboard.lock`. Si es false (Modo Zero-Touch con Auto-Bloqueo 'Nunca'), mantiene el socket USB residente para reconexion sin tocar el iPhone. |

---

## 5. Arquitectura de Ciclo de Vida USB y Diagnostico iOS 16.7.16

### Diagnostico y Restricciones de Hardware
En iOS 16.7.16 (Build 20H392, iPhone 8 GSM), las pruebas operacionales arrojan los siguientes resultados deterministas:
- **DVT Launch con pantalla apagada:** SI funciona. Verificado el 14-11-2026: con la captura en negro `((0, 0), (0, 0), (0, 0))`, `DvtProvider` + `ProcessControl.launch` lanza `iriun.usb.webcam` en 0,22 s. La causa real del fallo anterior no era la pantalla sino un **DDI obsoleto**: tras un reposo largo el montaje de `/Developer` queda "montado" pero sus servicios no responden y DVT devuelve `Connection was terminated abruptly`. Desmontar y remontar el DDI (`DeveloperDiskImageMounter.umount()` + `auto_mount()`) reanima los servicios.
- **Efecto colateral util:** al abrirse la app de camara, iOS enciende la pantalla por si mismo y la mantiene encendida mientras la camara esta activa. No hace falta despertar el panel antes de lanzar.
- **Reinicio como ultimo recurso:** `DiagnosticsService.restart()` devuelve el equipo en ~20 s con pantalla y servicios DVT activos. El motor lo usa solo si el launch y el remontaje fallan, con un bloqueo de 180 s entre reinicios.
- **WDA (WebDriverAgent):** No se encuentra instalado en el dispositivo (`InstallationProxyService` arroja lista vacia). Instalar WDA en Windows requiere firma periodica con cuenta de desarrollador Apple no disponible.
- **Teardown (`com.apple.springboard.lock`):** Pasa la pantalla del iPhone a captura negra `((0, 0), (0, 0), (0, 0))` de forma inmediata y mantiene el bus usbmuxd/lockdown activo (a diferencia de `diagnostics sleep` que apaga el controlador USB fisico).
- **PowerAssertions:** El subsistema acepta exitosamente `PreventUserIdleSystemSleep` y `PreventUserIdleDisplaySleep` en conexiones usbmux desacopladas. `UserIsActive` es rechazado con `InvalidRequest`.
- **Elevacion de Administrador (runas en Windows):** Verificado como INNECESARIO. El bus usbmuxd, la memoria compartida DirectShow (`Global\242C35CFE1974E5AB3C65625F6B417DD`), eventos Win32 y memoria OBS funcionan en usuario estandar. Se elimino la solicitud obligatoria de UAC en el lanzador Rust `iPhoneCam.exe`.

### Comparativa de Modos Operacionales

1. **Modo B (Zero-Touch - Preconfigurado en config.json):**
   - **Parametro:** `"ios_lock_on_exit": false`.
   - **Ajuste en el iPhone:** En **Ajustes > Pantalla y brillo > Bloqueo automatico**, seleccionar **30 segundos**. Se puede mantener el iPhone **sin codigo de acceso**. Ajustar el brillo al minimo para prolongar la vida util del panel LCD.
   - **Comportamiento al cerrar:** Al cerrar `iPhoneCam.exe`, el lanzador ejecuta `--teardown`: mata `iriun.usb.webcam` por DVT (es la app de camara quien mantiene el panel encendido con su `idleTimerDisabled`) y libera las aserciones de energia del motor. Desde ese instante el iPhone vuelve a contar su Bloqueo automatico y **apaga la pantalla solo en unos 30 s**, sin tocar el telefono.
   - **Comportamiento al abrir:** Al abrir `iPhoneCam.exe`, el motor lanza `iriun.usb.webcam` via Instruments DVT aunque el panel este apagado (medido: 4,96 s hasta el primer frame desde la pantalla en negro), y la propia app enciende la pantalla. Si el `launch` falla, remonta el DDI y, como ultimo recurso, reinicia el iPhone.
   - **Alimentacion:** Al estar conectado continuamente por cable Lightning a la PC, el iPhone se mantiene al 100% de carga.

2. **Modo A (Bloqueo Remoto Explicito - Opcional):**
   - **Parametro:** `"ios_lock_on_exit": true`.
   - **Comportamiento al cerrar:** Ademas de matar la app de camara, envia `com.apple.springboard.lock`. Ese bloqueo **solo surte efecto si el iPhone tiene codigo de acceso**; sin passcode la notificacion se descarta (ver *Apagar la Pantalla al Cerrar: Limites Reales*).
   - **Comportamiento al abrir:** Igual que el Modo B: no requiere tocar el telefono. El motor ejecuta la escalera autonoma: intento directo de `launch` por DVT (funciona con el panel apagado) â†’ si falla, desmonta y remonta el DDI y reintenta â†’ si aun falla, reinicia el iPhone (`auto_wake_restart`, por defecto `true`) y lanza la app al reconectar. El reinicio tiene un bloqueo de 180 s para no repetirse en bucle.

### Apagar la Pantalla al Cerrar: Limites Reales
Verificado de forma empirica el 14-11-2026 en iOS 16.7.16 (iPhone 8 `D201AP`, sin codigo de acceso):
- `DiagnosticsService.action("Sleep")` es la **unica** peticion de suspension reconocida por el rele de diagnostico, y el equipo la **deniega** con `ErrorCode -536870160` (`0xE00002F0`, `kIOReturnNotPermitted`). `sleep`, `Suspend`, `DisplaySleep`, `BacklightOff`, `DeepSleep`, `Standby`, `ScreenOff` y `Lock` devuelven `Status: UnknownRequest`.
- `com.apple.springboard.lock` **no hace nada sin codigo de acceso**: capturando `syslog_relay` durante el envio no aparece ni un solo evento de SpringBoard, backboardd, backlight ni framebuffer, y el panel siguio encendido 58 s. Sin passcode no existe estado de bloqueo que SpringBoard pueda activar.
- `com.apple.mobile.heartbeat` solo implementa `Polo` (ping); no expone comando de suspension.
- No hay servicio HID en iOS 16, asi que no se puede simular la pulsacion del boton lateral por USB.
- **Consecuencia:** en iOS 16 sin passcode no existe API para apagar el panel al instante. La via fiable es dejar que iOS lo apague por **Bloqueo automatico**: el teardown mata la app de camara y el panel se apaga solo en ~30 s. Alternativa pendiente de verificar: configurar un codigo de acceso, con lo que `com.apple.springboard.lock` si tendria estado de bloqueo real.

### Despertar de Pantalla: Limites Reales
Verificado de forma empirica en iOS 16.7.16 (iPhone 8, sin codigo de acceso):
- Ninguna API de usuario permite **encender** el panel desde reposo: Lockdown, NotificationProxy (`displayStatus`, `hasBlankedScreen`, `syncDidStart`, `screenWake`), InstallationProxy, AFC, Diagnostics, SpringBoardServices, MobileConfig, Heartbeat, `assertion_agent` y `PowerAssertion` fueron probados uno por uno (23 vias) sin exito.
- No existe servicio **HID** en iOS 16 (`com.apple.hid*`, `com.apple.dt.hid` â†’ `InvalidServiceError`), por lo que no se puede simular una pulsacion de boton por USB. HID solo existe en el stack CoreDevice de iOS 17+.
- La entidad `com.apple.calendars.Alarm` **no existe** en el sincronizador de iOS (`mobilesync` rechaza el registro), asi que no se puede disparar una alarma de calendario por USB.
- Lo que **si** funciona sin tocar el telefono: lanzar la app por DVT (que enciende el panel) y reiniciar el equipo (que arranca con el panel encendido). El motor usa ambas.

---

## 5. Operacion del Motor DeepFace IA Indetectable

El sistema cuenta con un motor neuronal de reemplazo facial en tiempo real acelerado por hardware en NVIDIA RTX 5060 Ti con CUDA 13.

### Procedimiento de Activacion
1. En la ventana de control `iPhone Studio Camera â€¢ by Moncayo`, dirigirse a la cuarta pestana: **DeepFace IA**.
2. La identidad facial objetivo se encuentra preconfigurada de fÃ¡brica en `config.json` con la imagen de referencia. Si se desea cambiar, hacer clic en **Cargar Fotografia de Identidad...** y seleccionar un nuevo rostro.
3. Activar el interruptor **Activar DeepFace IA**.
4. El motor cargara los modelos neuronales en GPU de forma automatica (rendimiento medido: 22-27 ms de swap, 30 FPS continuos).
5. En OBS Studio, tanto el driver DirectShow (`Iriun Webcam`) como `OBS Virtual Camera` y la URL multimedia reflejaran el rostro transformado de forma imperceptible y sin retraso.

### Parametros Preconfigurados de Fabrica (Senior Architecture)
- **Zoom Optico Puro (hw_zoom = 1.0):** El sensor opera en resolucion nativa 1:1 (2560x1440). Queda prohibido el zoom digital de sensor (4.0x) que producia ampliacion extrema x4.6 y degradacion visual.
- **Preservar Expresion Bucal (faceswap_preserve_mouth = false):** Desactivado por defecto. Inswapper genera la totalidad de la boca, labios y dientes de forma armonica y sintetica. Al abrir la boca o girar la cabeza, se erradica cualquier desfiguracion o desgarro mandibular.
- **Seguimiento One-Euro Acelerado (beta = 15.0, min_cutoff = 1.5):** Erradica el arrastre temporal y el retraso en movimientos bruscos de cabeza.
- **Roll-off de Angulo Extremo (Yaw Protection):** El motor atenua la opacidad automaticamente si el giro lateral supera los 45-50 grados, impidiendo artefactos grotescos en perfil completo.
- **Reinyeccion de Poros (faceswap_grain_reinject = 0.35):** Preserva el micro-grano de piel y poros de la camara original sobre la textura sintetica.

### Garantia de Cero Overhead (Bypass)
Cuando el interruptor **Activar DeepFace IA** se encuentra desactivado, los grafos neuronales se mantienen inactivos y el pipeline opera en ruta critica pura Zero-Copy NV12 directamente a la memoria de video sin consumo de CPU ni GPU adicional.

---

## 6. Ciclo de Vida Continuo de Estudio (Zero-Touch iPhone)

Para lograr una operacion transparente en produccion donde el operador no tenga que interactuar fisicamente con el telefono:
1. **Daemon Residente:** Al cerrar `iPhoneCam.exe`, la computadora desconecta limpiamente el socket USB pero NO mata el proceso en iOS. El daemon en el iPhone pasa a estado de reposo esperando nueva conexion en el puerto `4699`.
2. **Alimentacion Permanente:** Conectado por USB a la PC, el dispositivo se mantiene al 100% de bateria con temperatura controlada (30-33 C).
3. **Arranque Inmediato:** Al hacer doble clic en `iPhoneCam.exe`, la conexion se establece en menos de 200 ms sin tocar la pantalla ni requerir desbloqueo manual.
4. **Configuracion Requerida en iOS:** En el iPhone, ir a **Ajustes > Pantalla y brillo > Bloqueo automatico** y fijarlo en **Nunca**.

---

## 7. Pipeline DeepFace v2 en Vivo (Calidad de Estudio y Cero Latencia)

La arquitectura de transmision incorpora el motor modular `ai_faceswap_v2.py` y `swap_quality.py`:

### Mejoras Criticas Implementadas
1. **Deteccion por ROI Dinamico (`faceswap_roi_detect`):** El detector SCRFD corre centrado en el area activa del rostro previo en vez de escalar todo el cuadro a baja resolucion. La resolucion efectiva se mantiene en 640 px para deteccion completa y 320 px para ROI, eliminando el jitter de landmarks.
2. **Suavizado One-Euro (`faceswap_smooth`):** Filtra el micro-temblor de los 5 puntos faciales (`min_cutoff=1.5`, `beta=15.0`) sin introducir retardo en giros rapidos.
3. **Vencimiento de Rostro con TTL (`faceswap_ttl_frames: 6`):** Erradica las "caras fantasmas". Si el usuario sale de cuadro o tapa la cara, el rostro sintetico desaparece en maximo 6 cuadros (200 ms a 30 FPS).
4. **Correccion de Color LAB (`faceswap_color_match`):** Adapta la iluminacion y temperatura de la foto origen a las variaciones de luz ambiental del iPhone.
5. **Mascara con Taper Suave (`faceswap_edge_taper: 0.06`):** Hace converger el valor alfa exactamente a 0 en el borde del recorte de 128 px, suprimiendo cualquier contorno rectangular visible.
6. **Invalidacion de Cache MJPEG:** Sincronizacion directa via `faceswap.last_applied` en `push_raw_bgr`, asegurando que tanto OBS DirectShow como el stream web HTTP muestren el cuadro procesado.
7. **Telemetria Honesta en UI:** El panel refleja mediciones reales del frame-rate, tiempo de inferencia GPU y factor de ampliacion de encuadre en tiempo real.


### Reinicio Automatico del iPhone Desactivado y Estabilidad Senior (2026-12-11)
- **Incidente analizado (REA `engine.dll` + iOS syslog/ReportCrash + `powercfg`):**
  1. `config.json` contenia BOM UTF-8, provocando `JSONDecodeError` silencioso en `config_store.load_config()` y recayendo en `DEFAULT_CONFIG` (`3840x2160@30` 4K + `ios_lock_on_exit: True`).
  2. `_power_assertion_worker` adquiria `PreventUserIdleSystemSleep` y `PreventUserIdleDisplaySleep` una sola vez con `timeout=300.0` (5 min) sin renovarlas; prueba en vivo confirmo ademas que en iOS 16.7.16 `PreventUserIdleDisplaySleep` por si sola no detiene el bloqueo automatico de 30 s (`EOF a 28.96 s` sin pulso DVT).
  3. Las sesiones largas (1080p60 HEVC con `hw_zoom=5.0` en iPhone 8 `iPhone10,4` con bateria de 2851 ciclos, + sondeo `pc.launch` cada 14 s y desmontaje destructivo de DDI tras timeout) terminaban en caidas EOF alrededor de ~920 s, cierres de la app en iOS (`ReportCrash` en `CoreSymbolication`, cuelgues de hilo principal >4 s detectados en `webcam[473]` y historico `0x8BADF00D`), mientras Windows tenia `Equilibrado` con `STANDBYIDLE=900 s` (`0x384`) y Suspension Selectiva USB habilitada sin `SetThreadExecutionState` ni `TCP_NODELAY`.
  4. En analisis binario de `C:\Program Files (x86)\Iriun Webcam\engine.dll` (`FUN_10009980`, `FUN_10006800`, `FUN_1000f430`) se verificaron `TCP_NODELAY`, respuestas de keepalive (`0x03 -> 0x04000004`, `0x09 -> 0x09000010`), configuracion activa (`0x1a000010`) y opcode de control adicional `0x17`.
- **Correcciones aplicadas (Arquitectura Senior):**
  - **Lectura segura sin BOM (`utf-8-sig`) y `config.json` UTF-8 limpio:** [config_store.py](engine/config_store.py) tolera BOM al leer y [config.json](config.json) queda sin BOM (`1920x1080@60 hevc`, `ios_lock_on_exit: false`, `auto_wake_restart: false`).
  - **Elevacion de prioridad y anti-suspension en Windows y iOS ([webcam_core.py](engine/webcam_core.py)):** hilos `usb-hotplug-rx` y `usb-video-decode` en `THREAD_PRIORITY_ABOVE_NORMAL`, `timeBeginPeriod(1)`, `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` durante el streaming, `TCP_NODELAY=1` + `SO_KEEPALIVE=1` en el socket USB, y `pc.disable_memory_limit_for_pid(pid)` al lanzar `iriun.usb.webcam` por DVT.
  - **Renovacion de PowerAssertions y DVT Keep-Awake reciclado:** `_power_assertion_worker` renueva ambas aserciones cada `120 s` (margen amplio antes del timeout de `300 s`) cerrando sesiones `Lockdown` en `finally`. `_dvt_keepawake_worker` pulsa `pc.launch(..., kill_existing=False)` cada `20 s` (con timeout de `4 s`), recicla el canal `DvtProvider` cada `18` pulsos (~6 min) y evita fugas de descriptores en `DTServiceHub`.
  - **Reconexion no destructiva y watchdog RX/TX:** eliminada la captura `ScreenshotService` bloqueante de 4 s en reconexion; `_remount_developer_image` reintenta `auto_mount` antes de invocar `umount()`; el bucle USB detecta estancamiento silencioso RX (`>8 s` sin paquetes) y fallos consecutivos TX (`>=2`) para reconectar de inmediato, registrando cualquier opcode de control nuevo (`0x17`, etc.).
  - **Gobernador termico multi-etapa sin sobrescribir `config.json`:** `FrameRelayState.update_config(..., _persist=False)` protege `_base_cfg` al hacer `flush_config()`; `run_telemetry_worker` (cada `10 s`) escala automaticamente: `>=38.5 C` limita a `<=1080p@30`, `>=41.0 C` baja a `1280x720@30` y `>=43.0 C` baja a `1280x720@24`, restaurando el perfil base tras `90 s` estable en `<=36.0 C`.
- **Comandos de verificacion verificados:**
  - Compilacion y tests unitarios: `engine\venv\Scripts\python.exe -m py_compile engine\config_store.py engine\webcam_core.py`, `engine\venv\Scripts\python.exe engine\test_reconnect_logic.py`, `engine\venv\Scripts\python.exe engine\test_identity_score.py`, `engine\venv\Scripts\python.exe engine\webcam_core.py --self-test`.
  - Arranque interactivo/headless estable: `C:\Users\MONCAYO\Desktop\iPhoness\iPhoneCam.exe` o `engine\venv\Scripts\python.exe -u engine\webcam_core.py --no-gui`.

---

## 8. Upgrade Cinema Pro PC (RTX 5060 Ti NVENC + Color Science + Scopes + ISP) y App On-Device iPhoneStudioCam 3.0 (2026-12-24)

### Auditoria Binaria REA y Limites Reales
- Inspeccion de `C:\Program Files (x86)\Iriun Webcam\engine.dll` (sin tocar licencias ni watermarks) confirmo los comandos reales expuestos por el protocolo USB `iriun.usb.webcam`:
  - `0x0B` (`ESetVideoFormat`): `1, codec_id, width, height, float_fps`.
  - `0x12` (`EFocus`): `float_x, float_y, uint32_auto`.
  - `0x19` (`EFocusDistance`): `mode, float_dist`.
  - `0x10` (botones hardware): `2=torch`, `3=flip`, `4=zoom`, `5=AF lock`, `6=ISO`, `7=shutter`, `8=EV bias`, `9=WB`, `14=lens`.
- El protocolo `iriun.usb.webcam` NO expone bitrate, 10-bit/Log/ProRes ni grabacion interna.
- Limites fisicos del iPhone 8 (`iPhone10,4`, A11 Bionic, iOS 16.7.16): maximo nativo 4K@60 / 1080p@240, color ancho **Display P3** (`P3_D65`), foto **Bayer RAW DNG 12-bit**. No dispone de hardware ASIC para Apple Log, ProRes ni 10-bit 4:2:2 (y Blackmagic Camera de App Store exige A12+).

### Nuevos Modulos PC Implementados
- **`engine/cinema_pipeline.py`**:
  - Cargador y generador de **LUTs 3D `.cube`** (`parse_cube_lut`, `write_cube_lut`, `ensure_default_luts`). Al iniciar genera 3 LUTs `17x17x17` en `luts/`: `Sony_S-Cinetone_Studio.cube`, `Kodak_2383_Cinema.cube`, `iPhone_Pro_Natural.cube`.
  - Motor `CinemaColorEngine` con ejecucion multi-hilo en C (`PIL.ImageFilter.Color3DLUT` BGR->BGR, **12.8-13.9 ms a 1080p**, ~72-78 FPS solo LUT; **22.1 ms** con `denoise + Sony S-Cinetone`).
  - Perfiles integrados: `off`, `sony_scinetone`, `sony_slog3`, `iphone_pro`, `kodak_2383`, `lowlight_clean`.
  - Controles: `lut_strength`, `filmic_rolloff` (ACES), `shadows`, `highlights`, `vibrance` (proteccion tonos piel), `denoise` (SIMD `YCrCb` croma mitad de resolucion + luma suave), `halation`, `film_grain`.
  - `apply_luma_unsharp`: nitidez y micro-contraste exclusivamente en canal `Y` de `YCrCb` (sin amplificar ruido cromatico ni generar halos).
  - **Cinema Scopes solo para vista previa** (`apply_cinema_scopes`): `off`, `zebras` (95% IRE), `peaking`, `false_color`, `histogram`. Nunca se queman en OBS VirtualCam, MJPEG ni en la grabacion NVENC.
- **`engine/cinema_recorder.py`**:
  - Grabador local hardware no bloqueante (`queue.Queue(maxsize=48)`) usando PyAV con `hevc_nvenc` (RTX 5060 Ti, fallback `h264_nvenc` -> `libx264`).
  - Contenedor por defecto `.mkv` crash-safe (o `.mp4` fragmentado), `35/50/80 Mbps`, audio AAC `48 kHz` estereo sincronizado cuando esta disponible, salida en `captures\recordings\`.
- **`engine/config_store.py`, `engine/webcam_core.py`, `engine/studio_ui.py`**:
  - `is_optical_identity` actualizado para desactivar Zero-Copy NV12 cuando cualquier parametro Cinema este activo.
  - Nuevos controles ISP hardware: `hw_shutter_180` (regla 180 grados automatica `1 / (2 * fps)` con recalculo al cambiar FPS), `hw_shutter`, `hw_ev_bias`, `hw_af_lock`.
  - Boton `REC NVENC` con cronometro en vivo `REC MM:SS` en el encabezado de `studio_ui.py`, tarjetas `Cinema Pro` y `Monitoreo Cinema` en pestana `Imagen`, controles `180° / Obturador / EV / AF Lock` en pestana `Enfoque`, y tarjeta `Grabacion Cinema NVENC` en pestana `Formato`.
  - Nuevos endpoints REST locales (`http://127.0.0.1:8788`):
    - `POST /api/exposure` (`{"shutter": float}`)
    - `POST /api/shutter_180` (`{"enabled": bool}`)
    - `POST /api/exposure_bias` (`{"ev": float}`)
    - `POST /api/af_lock` (`{"locked": bool}`)
    - `POST /api/record/start` (`{"codec": "hevc_nvenc", "bitrate_mbps": 50, "container": "mkv"}`)
    - `POST /api/record/stop`
    - `GET /api/record/status`
    - `GET /api/luts`

### App Nativa On-Device `ios/iPhoneStudioCam` 3.0
- Grabacion interna desacoplada de USB (`Sources/Recorder/CinemaRecorder.swift`): `AVAssetWriter` HEVC hasta `85 Mbps` (4K60) / `50 Mbps` (1080p60) con **Display P3**, audio Linear PCM `48 kHz`, deteccion dinamica 10-bit (fallback automatico 8-bit Main en A11) y guardado directo en Fotos.
- `Sources/Camera/CameraEngine.swift`: modos `4K 60 / 4K 30 / 4K 24 / 1080p 60 / 1080p 120`, obturador `180°`, `ISO`, `EV`, `WB Kelvin+Tint`, enfoque manual, `AF Lock`, estabilizacion `.cinematicExtended -> .cinematic -> .standard`, y captura **Bayer RAW DNG 12-bit + HEIF**.
- `Sources/Encoder/VideoEncoder.swift` y `Sources/Network/UsbProtocolServer.swift`: salida **Annex-B** real con **VPS/SPS/PPS**, cero B-frames (`AllowFrameReordering=false`) y framing 100% compatible byte-a-byte con `webcam_core.py`.
- `Sources/ContentView.swift`: interfaz Sony Cinema Pro con boton `REC`, `RAW DNG`, `PRO ISP`, `180°`, `ESTAB` y modo `OLED OFF` (Blackout termico).
- Build sin Mac: workflow `.github/workflows/build-ios-ipa.yml` + `ios/iPhoneStudioCam/project.yml` (XcodeGen) para generar `iPhoneStudioCam.ipa` listo para Sideloadly / AltStore.

### Deteccion Dual-Bundle Automatica y Perfil Cinema Pro Activo
- `engine/webcam_core.py` e `ios/install_helper.py` detectan automaticamente ambos bundles en prioridad: `("com.studio.iphonestudiocam", "iriun.usb.webcam")`.
  - Si `iPhoneStudioCam` esta instalada en el iPhone, se lanza y mantiene viva automaticamente (DVT keep-awake y teardown leen `state.active_bundle_id` / iteran ambos candidatos).
  - Si solo esta `iriun.usb.webcam` instalada, opera en fallback automatico sin cambiar nada.
- `config.json` queda calibrado (UTF-8 sin BOM) con receta cinematografica **Sony S-Cinetone** (eliminando recorte digital `hw_zoom: 5.0` y sobre-nitidez de smartphone):
  - Formato y optica: `1920x1080@30 hevc`, `hw_zoom: 1.0`, `hw_shutter_180: true` (`1/60 s` a 30 fps; `1/48 s` al cambiar a 24 fps), `hw_ev_bias: -0.3`.
  - Base neutra sin doble contraste: `exposure_ev: 0.0`, `brightness: 0`, `contrast: 1.0`, `saturation: 1.0`, `temperature: 0`, `sharpness: 0.15`, `clarity: 0.15`.
  - Ciencia de color y textura organica: `cinema_profile: "sony_scinetone"`, `lut_strength: 0.85`, `filmic_rolloff: 0.45`, `shadows: 0.08`, `highlights: -0.12`, `vibrance: 1.0`, `denoise: 0.25`, `halation: 0.0`, `film_grain: 0.0` (sostiene **30 fps** constantes a 1080p; `vibrance`, `halation` y `film_grain` disponibles en UI).
  - Optimizacion `cinema_pipeline.py` (2026-12-24): `vibrance` (`56.5 -> 9.0 ms`), `halation` (`39.4 -> 4.5 ms`), `film_grain` (`42.5 -> 6.1 ms`), receta completa de 7 etapas (`138.7 -> 49.0 ms` a 1080p).
  - Grabacion NVENC: `rec_codec: "hevc_nvenc"`, `rec_bitrate_mbps: 50`, `rec_container: "mkv"`, conservando `ios_lock_on_exit: false` y `auto_wake_restart: false`.

### Pruebas y Verificacion Real (2026-12-24)
- `engine\venv\Scripts\python.exe -m unittest engine\test_cinema_pipeline.py -v`: **7/7 OK** (`0.68 s`).
- `engine\test_reconnect_logic.py`: **OK**; `engine\test_identity_score.py`: **OK**; `engine\test_swap_quality.py`: **18/18 OK**.
- `engine\webcam_core.py --self-test`: **OK** (`OBSVirtualCamVideo` + `IriunDirectShowSink`).
- Prueba real USB + RTX 5060 Ti `hevc_nvenc`: `LIVE_CONNECTED 1920x1080 USB-HEVC temp=33.1C`, `REC_START ok=True codec=hevc_nvenc`, `REC_STOP ok=True size_mb=3.24 frames=36 dropped=0`, `VERIFY_MKV codec=hevc size=1920x1080 frames_decoded=36`.
- Comandos nuevos de prueba:
  ```powershell
  engine\venv\Scripts\python.exe -m unittest engine\test_cinema_pipeline.py -v
  engine\venv\Scripts\python.exe engine\webcam_core.py --self-test
  ```
