# Plan de Implementacion: DeepFace IA Indetectable en Tiempo Real
**Engineered & Architected by Moncayo (c) 2026. All Rights Reserved.**

Este documento detalla la arquitectura tecnica, el presupuesto de latencia/VRAM y los pasos de ejecucion para el motor de intercambio facial neuronal integrado en iPhone Studio Camera.

---

## 1. Arquitectura del Pipeline Neuronal

El motor procesa el flujo de video en tiempo real a traves de una cadena de 6 fases aceleradas por hardware sobre NVIDIA GeForce RTX 5060 Ti (CUDA 13.3, 16 GB VRAM):

1. **Deteccion Facial (SCRFD 10G KPS):** Localizacion de rostros y puntos clave en espacio de coordenadas normalizadas mediante ONNX Runtime con proveedor CUDAExecutionProvider (~1.6 ms).
2. **Alineacion Biometrica (2DFAN 68 Landmarks):** Estimacion precisa de geometria y pose tridimensional (~0.8 ms).
3. **Inferencia de Identidad (Inswapper FP16):** Sintesis neuronal del rostro intercambiado manteniendo la dinamica gestual del usuario (~7.9 ms).
4. **Mascara de Oclusion Semantica (XSeg):** Segmentacion de microfonos, manos, dedos y marcos de gafas para evitar artefactos de superposicion (~2.4 ms).
5. **Ajuste de Color y Luminancia (MKL + Poisson Blending):** Transferencia lineal de gradientes de iluminacion Monge-Kantorovitch (~1.8 ms).
6. **Reinyeccion de Textura y Poros (High-Pass Recovery):** Extraccion del mapa de alta frecuencia del fotograma nativo del sensor del iPhone para erradicar el efecto de piel plastica (~0.6 ms).

Tiempo total estimado de ciclo: **~15.1 ms** (compatible con 60 FPS estables a 16.6 ms por fotograma).

---

## 2. Aislamiento y Cero Overhead

Cuando el interruptor de DeepFace IA se encuentra desactivado (`faceswap_enabled = false`):
- Los modelos neuronales no residen en VRAM ni ejecutan hilos de inferencia.
- El evaluador `is_optical_identity()` mantiene habilitada la ruta critica Zero-Copy NV12 directamente a la memoria compartida del driver de captura, consumiendo cero ciclos de procesamiento de transformacion facial.

---

## 3. Estado Real de Fases y Hallazgos de Auditoria (13-Nov-2026)

- [x] Fase 0: Auditoria de hardware y compatibilidad CUDA en RTX 5060 Ti (CUDA 13.3, onnxruntime-gpu 1.32.0 con TensorRT/CUDA, desinstalado paquete cpu conflictivo).
- [x] Fase 1: Correccion del pipeline v2 (`swap_quality.py` y `ai_faceswap_v2.py`):
  - Deteccion facial acotada en ROI a 320 px (en vez de procesar el frame completo de 2560 px), acelerando de ~18 ms a ~4.5 ms.
  - Tracker de landmarks con filtro temporal One-Euro para erradicar el jitter sin introducir lag.
  - Preservacion de expresion bucal nativa del operador mediante mascara eliptica real sincronizada con la voz.
  - Erradicacion de cara fantasma con politica TTL de 6 cuadros (limpia la cara si se pierde el rostro o se gira).
  - Correccion y emparejamiento de colorimetria en espacio LAB para igualar tonos de piel y bordes con degradado suave.
  - 18/18 pruebas unitarias automatizadas verificadas con exito.
- [x] Parche 2: Telemetria Honesta, Medicion y Resolucion de Desconexion iPhone:
  - Desacoplamiento de sockets usbmux para `PreventUserIdleSystemSleep` y `PreventUserIdleDisplaySleep`, resolviendo el cierre periodico de conexion a los 60 segundos por el bloqueo nativo de iOS.
  - Medicion real por etapas del pipeline de captura: `process` (filtros Rec.709 1440p) y `sink` (escritura en memoria compartida a OBS).
  - Telemetria de caras nuevas por segundo y ratio de repeticion expuesta en OSD y en interfaz de usuario.
  - Erradicacion de etiquetas estaticas ("~60 FPS"); indicador dinamico en UI: `{ms} ms swap | {new_faces} caras/s | {fps} fps`.
  - Calculo en vivo del factor de ampliacion facial vs tamano del modelo (128 px): indicador visual verde (<= 2.5), amarillo (2.5 - 4.0), rojo (> 4.0).
  - Inhabilitacion de switch de proteccion de oclusiones con subtitulo `(sin modelo - Fase 2)` para evitar falsa sensacion de seguridad.
- [x] Parche 3: Erradicacion de Deformacion Facial y Letrero Blanco iOS:
  - Eliminacion de la mascara estatica de boca en espacio de plantilla (`build_mouth_keep` fijo en 56,92) que provocaba deformacion grotesca al girar la cabeza o abrir la boca; desactivada por defecto para que Inswapper sintetice labios y articulacion continua.
  - Correccion de valor por defecto de `faceswap_preserve_mouth` a `False` en `studio_ui.py` y `config.json`.
  - Correccion de factor de zoom de sensor: restablecido `hw_zoom` a 1.0 (se encontraba en 4.0x provocando ampliacion extrema x4.6 sobre el sensor a 1440p).
  - Soporte de boca dinamica orientada por landmarks reales `kps_aligned[3:5]` en caso de activacion manual.
  - Proteccion de angulo extremo / perfil (Yaw Roll-off): atenuacion progresiva de la opacidad cuando la asimetria ocular-nasal supera 45-50 grados (yaw_factor > 0.55), evitando deformaciones aberrantes en tomas laterales.
  - Aceleracion de seguimiento One-Euro (`beta=15.0`) para erradicar el arrastre / lag temporal de landmarks durante movimientos rapidos de cabeza.
  - Diagnostico y solucion definitiva de desconexion a los 60s: iOS lockdown rechaza `PreventUserIdleDisplaySleep` (`InvalidRequest`), requiriendo configurar Bloqueo Automatico en 'Nunca' en el dispositivo.
  - Verificacion de ciclo de vida del iPhone: confirmadas rutinas activas de auto-arranque (`dvt.launch`) en caso de pantalla encendida, y desactivacion de apagado/bloqueo agresivo (`com.apple.springboard.lock`) para preservar el socket USB residente.
  - Paridad y Restauracion con iPhoneSIRVE: Tras auditar comparativamente la copia de seguridad funcional en `C:\Users\MONCAYO\Desktop\iPhoneSIRVE\iPhone` (commit `0d5dbc0`), se detecto que matar la app en iOS o bloquear la pantalla cerraba el socket USB 4699, impidiendo la reconexion en frio sin tocar el telefono debido a restricciones de seguridad en iOS 16. Se elimino por completo el teardown agresivo para igualar la persistencia de enlace de iPhoneSIRVE, restaurando el acceso instantaneo en modo directo sin intervencion manual.
  - Diagnostico de ventana emergente del launcher Rust (Codigo de salida 1): ocurre si la instancia previa es finalizada por `taskkill` o cierre forzado, mientras `session.log` culmina limpiamente.
- [x] Parche 4: Resolucion de Reconexion Manual USB y Despertar de iPhone (Senior Zero-Touch):
  - Erradicacion del congelamiento en 'Reinicio manual de conexion USB solicitado...': La señal manual no se evaluaba en STANDBY y quedaba atrapada en bucles DVT de 7 segundos. Incorporado `usb_reconnect_trigger = threading.Event()` con aborto forzado del socket USB y reintento instantaneo en <1 ms.
  - Optimizacion de DVT Launch: reduccion del timeout a 1.2s unico con `kill_existing=True` para reanimar instancias suspendidas en iOS, precedido de pulsos de activacion SpringBoard (`hasBlankedScreen`, `displayStatus`, `request_pairing`).
  - Sostenimiento de pantalla activa: reactivada la asercion `PreventUserIdleDisplaySleep` junto con `PreventUserIdleSystemSleep` en conexion usbmux desacoplada, evitando que tras 60s el iPhone apague la pantalla y desconecte el sensor.
  - Erradicacion definitiva de procesos zombi: sustituido el retorno estandar por `os._exit(code)` en `main()` de `webcam_core.py`, garantizando que al cerrar la ventana se liberen inmediatamente el mutex `Local\iPhoneStudioCamLauncherMutex_by_Moncayo` y los puertos.
  - Bloqueo automatico de pantalla al salir: ejecutada notificacion `com.apple.springboard.lock` conservando el proceso residente en el puerto 4699 para reconexion inmediata.
- [ ] Fase 2 (Pendiente): Integracion de modelo neuronal de oclusion real (XSeg/BiSeNet en ONNX) para manos, dedos y productos comerciales frente al rostro.
- [ ] Fase 3 (Pendiente): Evaluacion y migracion a modelo de alta resolucion (256/512 px) con licencia comercial autorizada.
- [ ] Fase 4 (Pendiente): Protocolo de benchmarking y verificacion de similitud biometrica ArcFace con `identity_score.py`.

*Para el informe tecnico detallado, consultar [AUDITORIA_COMPARATIVA_PIPELINE_LIVE_COMMERCE.md](file:///C:/Users/MONCAYO/Desktop/iPhone/AUDITORIA_COMPARATIVA_PIPELINE_LIVE_COMMERCE.md).*
