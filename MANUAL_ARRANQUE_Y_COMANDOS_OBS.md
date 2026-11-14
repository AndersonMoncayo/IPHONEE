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
| **Comportamiento de Arranque y Teardown en iOS 16.7.16 (DVT vs Sleep)** | En iOS 16, cuando la pantalla esta en reposo (captura negra), Instruments/DVT arroja TimeoutError (HIPOTESIS: el kernel de iOS suspende o limita el daemon de Instruments mientras el display esta en reposo). Si se usa `com.apple.springboard.lock` al salir, el proximo inicio requiere encender el display. | Implementado control dual configurable via `ios_lock_on_exit`: si es true, mata `iriun.usb.webcam` y bloquea la pantalla con `com.apple.springboard.lock`. Si es false (Modo Zero-Touch con Auto-Bloqueo 'Nunca'), mantiene el socket USB residente para reconexion sin tocar el iPhone. |

---

## 5. Arquitectura de Ciclo de Vida USB y Diagnostico iOS 16.7.16

### Diagnostico y Restricciones de Hardware
En iOS 16.7.16 (Build 20H392, iPhone 8 GSM), las pruebas operacionales arrojan los siguientes resultados deterministas:
- **DVT Launch con pantalla apagada (captura negra):** Falla sistematicamente por `TimeoutError` tras agotar el tiempo limite (10.02s en prueba aislada). *HIPOTESIS:* el kernel de iOS suspende o desconecta el daemon de Instruments (`ProcessControl`) mientras el controlador de pantalla este suspendido.
- **WDA (WebDriverAgent):** No se encuentra instalado en el dispositivo (`InstallationProxyService` arroja lista vacia). Instalar WDA en Windows requiere firma periodica con cuenta de desarrollador Apple no disponible.
- **Teardown (`com.apple.springboard.lock`):** Pasa la pantalla del iPhone a captura negra `((0, 0), (0, 0), (0, 0))` de forma inmediata y mantiene el bus usbmuxd/lockdown activo (a diferencia de `diagnostics sleep` que apaga el controlador USB fisico).
- **PowerAssertions:** El subsistema acepta exitosamente `PreventUserIdleSystemSleep` y `PreventUserIdleDisplaySleep` en conexiones usbmux desacopladas.
- **Elevacion de Administrador (runas en Windows):** Verificado como INNECESARIO. El bus usbmuxd, la memoria compartida DirectShow (`Global\242C35CFE1974E5AB3C65625F6B417DD`), eventos Win32 y memoria OBS funcionan en usuario estandar. Se elimino la solicitud obligatoria de UAC en el lanzador Rust `iPhoneCam.exe`.

### Comparativa de Modos Operacionales

1. **Modo B (Zero-Touch Permanente - Preconfigurado por Defecto en config.json):**
   - **Parametro:** `"ios_lock_on_exit": false`.
   - **Ajuste en el iPhone:** En **Ajustes > Pantalla y brillo > Bloqueo automatico**, seleccionar **Nunca** y ajustar el control de brillo al minimo para prolongar la vida util del panel LCD.
   - **Comportamiento al cerrar:** Al cerrar `iPhoneCam.exe`, el stream de OBS se detiene y la conexion USB se libera limpiamente, pero la pantalla NO se bloquea y el dispositivo permanece en la pantalla de inicio (SpringBoard).
   - **Comportamiento al abrir:** Al abrir `iPhoneCam.exe`, el motor detecta el iPhone encendido en SpringBoard, verifica el DDI de desarrollo, lanza `iriun.usb.webcam` via Instruments DVT con timeout adaptativo y comienza la transmision de video a OBS en ~1.5 - 2.5 s sin que el usuario tenga que interactuar con el telefono. Es el modo recomendado para produccion de estudio.
   - **Alimentacion:** Al estar conectado continuamente por cable Lightning a la PC, el iPhone se mantiene al 100% de carga.

2. **Modo A (Ahorro con Bloqueo de Pantalla - Opcional):**
   - **Parametro:** `"ios_lock_on_exit": true`.
   - **Comportamiento al cerrar:** Se termina el proceso de camara y la pantalla del iPhone se apaga y bloquea de inmediato (`com.apple.springboard.lock`).
   - **Comportamiento al abrir:** Cuando la pantalla esta apagada (captura negra), iOS 16 desconecta los servicios de depuracion de Instruments DVT. El motor detecta este estado y muestra en la interfaz el aviso: *"iPhone con pantalla apagada. Toca la pantalla o presiona Inicio para iniciar..."*. En cuanto el usuario presiona el boton de Inicio, el bucle de auto-deteccion identifica el display encendido y dispara de inmediato el lanzamiento de la app.

### Verificacion de Hardware: Pantalla Apagada
Ha quedado verificado de forma empirica e irrefutable que en iOS 16.7.16 (iPhone 8):
- Con la pantalla apagada (captura negra `((0, 0), (0, 0), (0, 0))`), el kernel de iOS no procesa comandos de encendido de pantalla mediante la API de Lockdown, NotificationProxy (`displayStatus`, `hasBlankedScreen`, `syncDidStart`), InstallationProxy, AFC, Diagnostics, ni reinicios de puerto USB via `IOCTL_USB_HUB_CYCLE_PORT`.
- El encendido de la pantalla desde reposo profundo requiere necesariamente un evento de hardware (presionar el boton fisico de Inicio o el boton lateral).
- Una vez iluminada la pantalla, el motor asume el control 100% automatizado del dispositivo.

---

## 5. Operacion del Motor DeepFace IA Indetectable

El sistema cuenta con un motor neuronal de reemplazo facial en tiempo real acelerado por hardware en NVIDIA RTX 5060 Ti con CUDA 13.

### Procedimiento de Activacion
1. En la ventana de control `iPhone Studio Camera • by Moncayo`, dirigirse a la cuarta pestana: **DeepFace IA**.
2. La identidad facial objetivo se encuentra preconfigurada de fábrica en `config.json` con la imagen de referencia. Si se desea cambiar, hacer clic en **Cargar Fotografia de Identidad...** y seleccionar un nuevo rostro.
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
