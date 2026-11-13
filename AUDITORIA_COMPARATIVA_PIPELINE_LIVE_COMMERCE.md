# Auditoria Comparativa: Pipeline de Live Commerce con IA vs Arquitectura de Referencia
**Sistema: iPhone Studio Camera & DeepFace IA Engine**  
**Lead Hardware: NVIDIA GeForce RTX 5060 Ti 16 GB | Intel/AMD 64 GB DDR4 | Windows 11**  
**Fecha de Auditoria:** 13 de Noviembre de 2026  
**Estado:** Documento de Inspeccion y Diagnostico Tecnico Operativo (Cero Cambios Aplicados)

---

## 1. Resumen Ejecutivo
El sistema actual cuenta con una base de ingesta optica superior gracias a la conexion nativa USB con iPhone (HEVC decodificado por GPU a 2560x1440) y una integracion fluida con OBS mediante el driver de memoria compartida DirectShow de Iriun. Sin embargo, el subsistema de transformacion de identidad facial opera actualmente con una implementacion minima de emergencia (Inswapper 128x128 con mascara eliptica fija y skip-frame rudimentario), careciendo por completo de mascaras de oclusion (XSeg/BiSeNet), restaurador facial (GPEN/CodeFormer), preservacion bucal, transferencia de color y conversion de voz o lip-sync. Para transmisiones profesionales de Live Commerce, el pipeline actual falla de forma critica cuando la mano o un producto cruzan el rostro y presenta una caida drastica de resolucion facial sobre el lienzo HD/2K.

---

## 2. Inventario Real con Evidencia Tecnica

### 2.1 Hardware y Controladores
- **GPU:** NVIDIA GeForce RTX 5060 Ti 16 GB (16,311 MiB VRAM).
- **Driver GPU:** NVIDIA WDDM Driver 610.88.
- **CUDA Runtime / UMD:** CUDA 13.3 (compatibilidad binaria con cu12/cu13).
- **Consumo VRAM Base (sistema en reposo):** 1,037 MiB / 16,311 MiB.

### 2.2 Entorno de Ejecucion y Librerias
- **Ruta de Entorno:** `C:\Users\MONCAYO\Desktop\iPhone\engine\venv`
- **Python:** Version 3.13.3 (64-bit).
- **ONNX Runtime:** `onnxruntime-gpu` version 1.31.1.
  - Providers registrados y verificados: `['TensorrtExecutionProvider', 'CUDAExecutionProvider', 'CPUExecutionProvider']`.
- **InsightFace:** Version 2.1.
- **Librerias de Vision y Procesamiento:** `opencv-python 4.10.x`, `scikit-image 0.26.0`, `scipy 1.18.1`, `numpy 2.5.4`, `av 19.0.2` (PyAV).
- **Paquetes CUDA integrados en venv:** `nvidia-cublas-cu12 12.9.2.10`, `nvidia-cudnn-cu12 9.28.1.4`, `nvidia-cuda-nvrtc-cu12 12.9.86`.

### 2.3 Origen de Codigo y Modelos
- **Modulo de Face Swap (`engine/ai_faceswap.py`):** Construido a partir de ingenieria inversa del repositorio oficial `Deep-Live-Cam` (descarga localizada en `C:\Users\MONCAYO\Downloads\Deep-Live-Cam-main.zip` del 12/11/2026 23:37).
- **Modelos Almacenados en `C:\Users\MONCAYO\.insightface\models\`:**
  - `inswapper_128.onnx`: 555.3 MB (modelo Inswapper FP32 estandar a resolucion 128x128).
  - Paquete `buffalo_l`: `det_10g.onnx` (16.9 MB, SCRFD 10G KPS), `w600k_r50.onnx` (174.4 MB, ArcFace ResNet50), `2d106det.onnx` (5.0 MB), `1k3d68.onnx` (143.6 MB), `genderage.onnx` (1.3 MB).
  - Paquete `buffalo_s`: Presente como alternativa ligera (`det_500m.onnx`, `w600k_mbf.onnx`).

### 2.4 Estado Real de Componentes vs Lo Declarado en Documentacion
- **Deteccion Facial:** SCRFD 10G ejecutado sobre el frame escalado a ancho 640px. Opera mediante `det_app.det_model.detect` con 5 puntos clave (KPS). Se ejecuta cada 2 cuadros con cache estatico en el fotograma intermedio.
- **Alineacion Biometrica:** `norm_crop2` de InsightFace con matriz afin 2D basada en los 5 puntos clave para recorte de 128x128. Los modelos de 68 y 106 landmarks NO estan activos en el loop de inferencia en tiempo real.
- **Inferencia de Identidad:** Inswapper 128x128 FP32 en hilo de fondo (`DeepFaceAsyncWorker`) con cola de 1 elemento (`queue.Queue(maxsize=1)`).
- **Mascaras de Oclusion (XSeg / BiSeNet):** **NO IMPLEMENTADAS**. Aunque `PLAN_IMPLEMENTACION_DEEPFACE.md` y `config.json` declaran `faceswap_occlusion_protection: true`, no existe ningun grafo neuronal de segmentacion en `ai_faceswap.py`.
- **Preservacion de Expresion Bucal:** **NO IMPLEMENTADA**. No existe mascara dinamica de labios o dientes.
- **Mascara de Foco/Pegado:** Mascara estatica eliptica difusa precalculada de 128x128 píxeles generada mediante `cv2.ellipse` y desenfoque gaussiano de 31x31.
- **Restaurador Facial (Enhancer):** **NO IMPLEMENTADO**. No hay GPEN, GFPGAN ni CodeFormer. Unicamente existe una extraccion pasa-altos basica del canal Y original (`cv2.subtract`) para reinyeccion de grano.
- **Estabilidad Temporal:** **NO IMPLEMENTADA**. No hay filtro One-Euro ni suavizado exponencial (EMA) sobre los puntos clave ni sobre la mascara.
- **Transferencia de Color:** **NO IMPLEMENTADA**. No hay MKL, LAB transfer ni Poisson Blending en el codigo de pegado.
- **Audio y Conversion de Voz:** El audio actual es la captura cruda del microfono del iPhone enviada por HTTP (`http://127.0.0.1:8788/audio.wav`). No existe RVC, Seed-VC ni motor de voz virtual.
- **Sincronia Labial (Lip-Sync):** **NO IMPLEMENTADA**. No hay MuseTalk ni modelos de sincronizacion labial en tiempo real.
- **Salida y OBS Studio:** OBS Studio 33.0.0 instalado en `C:\Program Files\obs-studio\bin\64bit\obs64.exe`. Ingesta mediante driver DirectShow de Iriun (`Global\242C35CFE1974E5AB3C65625F6B417DD`).
- **Etiqueta Legal de IA:** **NO CONFIGURADA** en el pipeline ni en las escenas de OBS.
- **Consentimiento de Identidad:** No existe documentacion de consentimiento o verificacion sintetica para la imagen cargada (`frames_audit_12.jpg`).

---

## 3. Mediciones y Benchmarks del Sistema

| Metrica | Valor Medido / Estado | Evidencia y Metodologia |
| :--- | :--- | :--- |
| **Resolucion y FPS Ingesta** | 2560x1440 @ 30.0 FPS | Conexione USB HEVC por hardware via PyAV CUDA (`session.log`). |
| **Tiempo Inferencia Inswapper** | 21.0 ms - 23.5 ms | Medido en worker asincrono CUDA (`session.log` / commit `ef2c074`). |
| **Tiempo de Composicion (`_fast_paste_back`)** | 1.4 ms - 1.8 ms | Operacion afin SIMD en CPU / memoria compartida. |
| **FPS Efectivos de Render** | 30.0 FPS (con 1 frame de retraso facial) | Worker desacoplado entrega el fotograma n-1 mientras la camara avanza a tiempo real. |
| **Latencia Extremo a Extremo (Camara -> OBS)** | NO MEDIDO con reloj filmado | Estimado teorico de pipeline: 85 ms - 130 ms. |
| **VRAM Proceso Motor Python** | 1,850 MiB - 2,400 MiB | SCRFD + Inswapper + PyAV HEVC decoder. |
| **VRAM Total en Uso (Sistema)** | ~3,400 MiB / 16,311 MiB | Medido con `nvidia-smi` en reposo de streaming (12.9 GB libres). |
| **Desfase Audio-Video (Lip-Sync Drift)** | NO MEDIDO en ms | Audio viaja sin retardo por WAV; video acumula latencia de decodificacion y render (~100 ms desfase perceptible). |
| **Tasa de Error en Oclusiones (Mano/Producto)** | 100% de fallo visual | La cara sintetica se proyecta encima del objeto por ausencia de mascara XSeg/BiSeNet. |
| **Tasa de Error en Giros de Cabeza (>35°)** | Alta distorsion / colapso | Inswapper 128 pierde coherencia geometrica al alinearse con solo 5 puntos clave. |
| **Similitud ArcFace Cosine y Varianza (Flicker)** | NO MEDIDO formalmente | Ausencia de script automatizado de evaluacion de tensores de identidad. |

---

## 4. Tabla Comparativa Exhaustiva

| Componente | Lo que tenemos hoy | Lo que propone la referencia | Brecha Tecnica | Impacto en Calidad | Esfuerzo de Implementacion | ¿Cabe en RTX 5060 Ti 16 GB? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Captura y Control Optico** | iPhone USB nativo 1440p HEVC decodificado en GPU con control de ISO/WB/EV | Camara USB 1080p60 generica via OpenCV DirectShow | Ninguna (lo actual es superior en fidelidad optica y exposicion) | Alto (a favor del setup actual) | Ninguno (ya operativo) | Si (< 400 MB VRAM) |
| **Chroma Key y Fondo** | Ingesta limpia a OBS, chroma delegado a filtros de OBS | Chroma nativo en OBS o NVIDIA Broadcast / RobustVideoMatting | No hay matting neuronal en Python; depende de la tela verde en OBS | Medio | Bajo (configuracion en OBS) | Si |
| **Deteccion y Landmarks** | SCRFD 10G con 5 puntos clave, reescalado a 640w con skip-frame cada 2 cuadros | RetinaFace / SCRFD con landmarks 2D106 o 3D68 | Faltan landmarks densos para modelar la malla tridimensional del rostro | Alto | Medio | Si (~120 MB VRAM) |
| **Modelo de Face Swap** | Inswapper 128x128 FP32 (InsightFace) en hilo asincrono | DFM entrenado (DeepFaceLive) o Inswapper/Hyperswap/Reswapper 256/512 | Resolucion extremadamente baja (128px produce borrosidad severa en live commerce) | Critico | Alto | Si (Inswapper 256 / Ghost consume ~1.2 GB VRAM) |
| **Mascaras de Oclusion** | Mascara eliptica difusa estatica de 128x128 | XSeg / BiSeNet / Occlusion Mask para manos y productos | Cero proteccion de oclusion: el rostro se estampa sobre manos y articulos | Critico | Medio | Si (~450 MB VRAM) |
| **Mascara de Boca y Dientes** | Ninguna (reemplaza toda la cavidad bucal) | Mouth mask para retener dientes, lengua y articulacion real | Desconexion de naturalidad al hablar y hablar rapido | Alto | Medio | Si (integrada con BiSeNet) |
| **Restauracion / Enhancer** | Extraccion pasa-altos basica de textura sobre canal Y | GPEN / GFPGAN / CodeFormer a bajo peso | El rostro carece de definicion de ojos y pestañas; se ve sintetico | Alto | Medio-Alto | Si (GPEN-BFR-512 en FP16 toma ~1.5 GB VRAM) |
| **Estabilidad Temporal** | Skip-frame simple (copia de landmarks n-1) | Filtro One-Euro o EMA para landmarks y bordes | Micro-vibraciones y saltos perceptibles al mover la cabeza | Alto | Bajo | Si (< 5 MB VRAM, puro calculo CPU/Torch) |
| **Transferencia de Color** | Blending directo BGR con mascara eliptica | LAB / Reinhard transfer entre rostro sintetico y piel real | Desfase de tono de piel entre el crop del rostro y el cuello real | Medio-Alto | Bajo | Si (< 10 ms CPU o kernel CUDA) |
| **Conversion de Voz** | Microfono crudo del iPhone por HTTP sin modificacion | Seed-VC tiny o RVC v2 en tiempo real con cable virtual | La voz no corresponde a la identidad virtual presentada | Critico | Medio-Alto | Si (RVC ONNX en FP16 toma ~1.8 GB VRAM) |
| **Lip-Sync (TTS + Audio)** | Inexistente | MuseTalk en tiempo real sobre frame swappeado | No aplica en la modalidad de presentador humano en vivo con microfono | Bajo para modo humano; Alto para bot 100% IA | Muy Alto | Inviable a 30 FPS concurrentes en tiempo real |
| **Salida a OBS** | Iriun DirectShow Sink Win32 + Stream MJPEG | OBS Virtual Cam / NDI con retardo de sincronia | Setup actual muy eficiente; falta calibrar el retardo de audio en OBS | Bajo | Bajo (ajuste de delay) | Si |
| **Etiqueta Legal de IA** | Inexistente | Capa fija visible "Presentador generado con IA" | Incumplimiento normativo UE/China/TikTok | Legal Critico | Minimo (capa de texto en OBS) | Si (0 VRAM) |
| **Consentimiento de Identidad** | Imagen `frames_audit_12.jpg` sin validar procedencia | Identidad 100% sintetica o con autorizacion escrita | Riesgo etico, legal y baneo de plataforma | Legal Critico | Minimo (generar rostro sintetico) | N/A |
| **Seguridad de Descargas** | Descarga ZIP de Deep-Live-Cam e InsightFace manual | Repos oficiales con verificacion de hashes y firmas | Sin validacion de hashes SHA-256 en tiempo de arranque | Medio | Bajo | N/A |

---

## 5. Critica Tecnica en Ambos Sentidos

### 5.1 Ventajas del Setup Actual sobre la Referencia
1. **Calidad de Senal Optica (iPhone USB Direct):** La referencia plantea una captura standard tipo cámara web 1080p60 DirectShow. El pipeline implementado en `webcam_core.py` aprovecha la óptica del iPhone a 1440p con decodificación de hardware NVDEC por GPU (`hevc_cuvid`), permitiendo control milimétrico de exposición manual, balance de blancos en Kelvin y enfoque bloqueado por paquetes de control USB nativos. Esto supera ampliamente el ruido de sensores de webcams comerciales convencionales.
2. **Sink DirectShow de Memoria Compartida Win32:** El uso de `IriunDirectShowSink` con mapping en memoria del kernel de Windows (`Global\242C35CFE1974E5AB3C65625F6B417DD`) es considerablemente más eficiente y presenta menor sobrecarga de CPU que enlaces NDI por red local o bridges virtuales emulados por software.
3. **Desacoplamiento Asincrono del Swap:** Mantener la decodificación de la cámara y el render de salida desacoplados de la inferencia de identidad mediante un hilo worker y buffer unitario previene caídas catastróficas de frames en la transmisión de OBS si la GPU experimenta un pico de carga.

### 5.2 Elementos No Viables o Cuestionables de la Referencia en RTX 5060 Ti
1. **MuseTalk + Inswapper en Tiempo Real Simultaneo:** MuseTalk es un modelo de difusión latente / cross-attention pesado. En una RTX 5060 Ti (con bus de memoria de 128 bits), intentar ejecutar decodificación HEVC + Inswapper + MuseTalk + RVC + NVENC OBS simultáneamente a 30 fps provocará que la latencia por fotograma supere los 90-120 ms únicamente en inferencia, incumpliendo la meta de latencia total < 250 ms. **Decision de arquitectura:** Para presentadores reales con producto en mano frente a cámara, el lip-sync es redundante e indeseable; la voz debe generarse mediante **Conversion de Voz en Tiempo Real (RVC / Seed-VC)** sobre el habla real del operador, preservando la articulación labial biológica nativa.
2. **Modelos DFM (DeepFaceLive) como Requisito Universal:** Entrenar un modelo DFM específico demanda días de GPU y un dataset exhaustivo de miles de fotogramas de la identidad objetivo. En entornos comerciales ágiles, los modelos de una sola foto (zero-shot) de alta resolución (256/512 px) con TensorRT ofrecen un equilibrio muy superior entre tiempo de despliegue y calidad perceptual.
3. **Procesamiento Facial a Lienzo Completo 1440p:** Ejecutar transformaciones afines y segmentaciones sobre 2560x1440 desperdicia ancho de banda de memoria. El pipeline debe realizar un recorte centrado vertical de 1080x1920 previo a la inferencia.

---

## 6. Plan Priorizado de Remediacion e Implementacion

### Prioridad 1: Segmentacion de Oclusiones Semanticas en Tiempo Real (BiSeNet / XSeg)
- **Problema que resuelve:** Erradica el fallo de la cara sobrepuesta sobre la mano o el producto cuando el vendedor muestra un artículo frente a la cámara.
- **Implementacion:** Incorporar un modelo BiSeNet ONNX FP16 ejecutado con `CUDAExecutionProvider` para generar una máscara binaria de manos, dedos y objetos sobre el crop facial, combinándola con el pegado.
- **Parametros:** `bisenet_face_parser.onnx`, inferencia sobre crop 512x512 a < 4.5 ms.
- **Metrica de Exito:** Reduccion de fallas visibles por oclusion de 100% a < 2 por minuto.
- **Rollback:** Conmutador booleano `faceswap_occlusion_protection: false` en `config.json`.

### Prioridad 2: Filtro de Suavizado Temporal One-Euro sobre Landmarks y Mascara
- **Problema que resuelve:** Elimina el temblor ("jitter") y parpadeo de identidad entre cuadros consecutivos.
- **Implementacion:** Reemplazar el skip-frame binario (`count % 2`) por una clase `OneEuroFilter` matemática en CPU/NumPy aplicada sobre las coordenadas de los 5 puntos clave antes de `norm_crop2`, y suavizado exponencial (EMA $\alpha=0.85$) en la traslación de la máscara.
- **Parametros:** $f_c^{min} = 1.0\text{ Hz}$, $\beta = 0.007$, $d_{cutoff} = 1.0\text{ Hz}$.
- **Metrica de Exito:** Varianza de embedding ArcFace inter-frame reducida en > 70%; estabilidad visual del rostro al hablar.
- **Rollback:** Asignar $\beta = 0$ y $f_c^{min} = 100$ para bypass instantáneo.

### Prioridad 3: Actualizacion de Resolucion del Swap (Inswapper 256 / Ghost) + Transferencia de Color LAB
- **Problema que resuelve:** Corrige la cara borrosa y desenfocada (efecto "cabeza de plastico 128px") y unifica el tono de piel con el cuello real.
- **Implementacion:** Reemplazar el grafo `inswapper_128.onnx` por una variante optimizada en 256x256 o 512x512 compilada con TensorRT, e incorporar corrección de color Reinhard en espacio de color CIE LAB (`cv2.cvtColor`) entre la región facial original y la sintetizada.
- **Metrica de Exito:** Nitidez facial coherente con el sensor 1080p/1440p; eliminación de costuras de tono de piel en el borde del mentón.
- **Rollback:** Mantener fallback al archivo `inswapper_128.onnx` mediante flag de configuración.

### Prioridad 4: Pipeline de Conversion de Voz en Tiempo Real (RVC v2 CUDA)
- **Problema que resuelve:** Sustituye la voz del operador por la voz de la identidad virtual preservando la intonación y emoción del directo.
- **Implementacion:** Levantar un proceso de audio desacoplado ejecutando RVC v2 (modelo de voz FP16 sobre CUDA) conectado mediante VB-Audio Virtual Cable hacia OBS, aplicando un retardo estático de sincronía en OBS Studio (~110 ms) para coincidir con la latencia del video.
- **Parametros:** Modelo `.pth`/`.onnx` específico de la identidad, tamaño de ventana de audio (hop_length) de 128/256 para latencia < 70 ms.
- **Metrica de Exito:** Latencia de voz < 80 ms; sincronía labial perceptual dentro de los límites de ±40 ms.
- **Rollback:** Conmutar la fuente de audio en OBS directamente a `http://127.0.0.1:8788/audio.wav`.

### Prioridad 5: Capa de Etiqueta Obligatoria y Estandarizacion de Identidad Sintetica
- **Problema que resuelve:** Cumplimiento normativo estricto para evitar bloqueos y baneos de canal en plataformas de Live Commerce (TikTok, Meta, normativa de la UE y regulaciones asiáticas).
- **Implementacion:** Crear una identidad de rostro y voz 100% sintética (generada por IA, no existente en el mundo real) con comprobante de creación, e insertar en la plantilla de OBS Studio una capa de texto fija y visible en la esquina superior/inferior: `Presentador generado con IA`.
- **Metrica de Exito:** 100% de cumplimiento legal en plataformas globales.
- **Rollback:** Ocultar la capa de texto en OBS si la plataforma no lo requiere en un entorno privado.
