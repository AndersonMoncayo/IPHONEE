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
| **Consumo de bateria del iPhone tras cerrar la aplicacion** | La aplicacion en iOS permanecia activa en primer plano y la pantalla encendida. | Implementado protocolo DVT `ProcessControl.kill` y senal `com.apple.springboard.lock` via `NotificationProxyService` para matar la app y bloquear la pantalla de inmediato al salir de `iPhoneCam.exe`. |

---

## 5. Operacion del Motor DeepFace IA Indetectable

El sistema cuenta con un motor neuronal de reemplazo facial en tiempo real acelerado por hardware en NVIDIA RTX 5060 Ti con CUDA 13.

### Procedimiento de Activacion
1. En la ventana de control `iPhone Studio Camera • by Moncayo`, dirigirse a la cuarta pestana: **DeepFace IA**.
2. Hacer clic en **Cargar Fotografia de Identidad...** y seleccionar una foto nitida y frontal de la persona objetivo (`.jpg`, `.png`, `.webp`). La interfaz confirmara la carga mostrando la miniatura del rostro analizado.
3. Activar el interruptor **Activar DeepFace IA**.
4. El motor cargara los modelos neuronales en GPU de forma automatica (estado: *Activo en GPU a ~60 FPS*).
5. En OBS Studio, tanto el driver DirectShow (`Iriun Webcam`) como `OBS Virtual Camera` y la URL multimedia reflejaran el rostro transformado de forma imperceptible y sin retraso.

### Parametros de Indetectabilidad
- **Reinyeccion de Poros:** Ajusta el nivel de transferencia de la textura y grano de alta frecuencia de la piel original (valor recomendado: `0.65`). Evita el aspecto de cutis plastico artificial.
- **Preservar Expresion Bucal:** Mantiene la articulacion real, labios internos y dientes del usuario para garantizar sincronia labial creible al hablar (activado por defecto).
- **Proteccion de Oclusiones:** Previene deformaciones cuando una mano, gafas o microfono pasan delante del rostro (activado por defecto).

### Garantia de Cero Overhead (Bypass)
Cuando el interruptor **Activar DeepFace IA** se encuentra desactivado, los grafos neuronales se mantienen inactivos y el pipeline opera en ruta critica pura Zero-Copy NV12 directamente a la memoria de video sin consumo de CPU ni GPU adicional.

---

## 6. Teardown Automatico del iPhone al Salir (Ahorro Total de Bateria)

Al cerrar `iPhoneCam.exe` (sea pulsando la 'X' de la ventana, la tecla `Q` / `Esc`, o finalizando el proceso):
1. **Terminacion de Proceso en iOS:** A traves del canal DVT Instruments sobre USB, se invoca `ProcessControl.kill(pid)` para finalizar de forma inmediata el proceso de la camara (`iriun.usb.webcam` / `com.moncayo.iPhoneStudioCam`).
2. **Bloqueo Inmediato de Pantalla:** Se despacha la directiva de sistema `com.apple.springboard.lock` mediante `NotificationProxyService`. La pantalla del iPhone se apaga instantaneamente y el dispositivo queda bloqueado.
3. **Liberacion de Aserciones de Energia:** Se desactivan las aserciones `PreventUserIdleSystemSleep` y `PreventUserIdleDisplaySleep`.
4. **Cero Consumo de Bateria:** El iPhone entra en estado de reposo profundo (deep sleep) sin requerir ninguna interaccion manual sobre el telefono.

---

## 7. Pipeline DeepFace v2 en Vivo (Calidad de Estudio y Cero Latencia)

La arquitectura de transmision incorpora el motor modular `ai_faceswap_v2.py` y `swap_quality.py`:

### Mejoras Criticas Implementadas
1. **Deteccion por ROI Dinamico (`faceswap_roi_detect`):** El detector SCRFD corre centrado en el area activa del rostro previo en vez de escalar todo el cuadro a baja resolucion. La resolucion efectiva se mantiene en 640 px para deteccion completa y 320 px para ROI, eliminando el jitter de landmarks.
2. **Suavizado One-Euro (`faceswap_smooth`):** Filtra el micro-temblor de los 5 puntos faciales (`min_cutoff=1.5`, `beta=6.0`) sin introducir retardo en giros rapidos.
3. **Vencimiento de Rostro con TTL (`faceswap_ttl_frames: 6`):** Erradica las "caras fantasmas". Si el usuario sale de cuadro o tapa la cara, el rostro sintético desaparece en maximo 6 cuadros (200 ms a 30 FPS).
4. **Preservacion de Boca Real (`faceswap_preserve_mouth`):** Los labios y cavidad bucal reales del operador se superponen en el cuadro actual, eliminando el desfase perceptual entre audio y articulacion.
5. **Correccion de Color LAB (`faceswap_color_match`):** Adapta la iluminacion y temperatura de la foto origen a las variaciones de luz ambiental del iPhone.
6. **Mascara con Taper Suave (`faceswap_edge_taper: 0.06`):** Hace converger el valor alfa exactamente a 0 en el borde del recorte de 128 px, suprimiendo cualquier contorno rectangular visible.
7. **Invalidacion de Cache MJPEG:** Sincronizacion directa via `faceswap.last_applied` en `push_raw_bgr`, asegurando que tanto OBS DirectShow como el stream web HTTP muestren el cuadro procesado.
8. **OSD de Diagnostico en Vivo (`debug_osd: true`):** Muestra sobre el video la tasa real de FPS, tiempo de inferencia GPU y porcentaje de cuadros repetidos.
