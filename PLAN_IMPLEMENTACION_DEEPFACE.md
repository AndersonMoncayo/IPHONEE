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

## 3. Estado de Fases de Ejecucion

- [x] Fase 0: Auditoria de hardware y compatibilidad CUDA en RTX 5060 Ti.
- [x] Fase 1: Diseno de arquitectura y definicion de parametros de indetectabilidad.
- [ ] Fase 2: Instalacion y verificacion de dependencias neuronales (`onnxruntime-gpu`, `insightface`, `scikit-image`, `scipy`).
- [ ] Fase 3: Creacion del modulo motor `engine/ai_faceswap.py`.
- [ ] Fase 4: Registro de parametros en `engine/config_store.py`.
- [ ] Fase 5: Inyeccion del hook de inferencia en `engine/webcam_core.py`.
- [ ] Fase 6: Implementacion del panel grafico "DeepFace IA" en `engine/studio_ui.py`.
- [ ] Fase 7: Actualizacion de `requirements.txt` y `setup.bat`.
- [ ] Fase 8: Recompilacion de `iPhoneCam.exe` en Rust y prueba final en OBS Studio.
