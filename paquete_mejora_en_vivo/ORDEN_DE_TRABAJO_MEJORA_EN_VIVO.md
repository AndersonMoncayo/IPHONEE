# ORDEN DE TRABAJO — Mejora del pipeline en vivo (iPhone → motor → OBS)

Base: el código real de `ai_faceswap.py`, `config.json` y los fragmentos de `webcam_core.py` que pegó el agente.
Todo lo de abajo está marcado como **CONFIRMADO** (leído en el código), **MEDIDO** (en pruebas sintéticas) o **POR VERIFICAR** (no se pudo comprobar sin sus modelos/GPU).

---

## 0. Condiciones antes de transmitir con esto (no son opcionales)

1. **Identidad:** la cara de origen (`frames_audit_12.jpg`) debe ser sintética o de una persona que dio permiso escrito. El agente dijo que no puede saber su procedencia: hay que responderlo.
2. **Etiqueta "Presentador generado con IA"** visible todo el tiempo en OBS (China desde feb-2026, UE desde ago-2026, políticas de las plataformas).
3. **Licencias de los modelos** (sección 6) resueltas si se van a vender productos.

---

## 1. Hallazgos en el código

| # | Hallazgo | Estado | Dónde |
|---|----------|--------|-------|
| 1 | **El detector corre a 320 px, no a 640.** `det_app.prepare(det_size=(320,320))` fija la entrada de SCRFD y la llamada `det_model.detect(det_img, ...)` no pasa `input_size`. El cuadro de 2560 px baja a 640 y SCRFD lo baja otra vez a 320: la cara se detecta a ~1/8 de resolución. Landmarks imprecisos → jitter y mala pose. | CONFIRMADO en código. Verificar: `print(det_app.det_model.input_size)` | `ensure_models_loaded` (`det_app.prepare`) y `swap_frame` (`det_model.detect`) |
| 2 | **Cara fantasma.** `_cached_kps` nunca vence: si la detección falla (mano, giro, salir de cuadro), sigue pegando la cara en el último sitio. | CONFIRMADO | `swap_frame`, bloque `run_detection` / `self._cached_kps` |
| 3 | **Se detecta solo cada 2 cuadros** y en los alternos se usan landmarks del cuadro anterior. Con ~5 ms de detección no hay razón para saltarlos. | CONFIRMADO | `swap_frame`, `self._det_count % 2 == 0` |
| 4 | **La expresión pegada va atrasada.** El worker devuelve el último resultado (de 1–3 cuadros atrás) y se pega con la posición actual. La boca de la cara virtual queda 33–100 ms detrás de la boca real y de la voz. | CONFIRMADO (diseño) | `swap_frame` pasos 4 y 5 |
| 5 | **Tres banderas muertas:** `faceswap_occlusion_protection`, `faceswap_preserve_mouth`, `faceswap_blend_softness` están en `config.json` pero ningún código las lee. Solo se leen `faceswap_grain_reinject` y `faceswap_similarity`. Dan falsa sensación de protección. | CONFIRMADO | `config.json` |
| 6 | **La máscara no llega a 0 en el borde del recorte** (el `GaussianBlur` refleja el borde). Alfa en el borde: hasta 114/255 → contorno recto tenue alrededor de la cara. | MEDIDO | `_get_soft_alpha_128` |
| 7 | **Errores mudos:** `except Exception: LOG.debug(...)` en el worker y en `swap_frame`. Si el worker falla, la cara se congela y no queda registro. | CONFIRMADO | `_async_worker_loop` y `swap_frame` |
| 8 | **Posible MJPEG sin swap.** `swap_frame` pega *in-place*. En `push_raw_bgr`, `out_bgr is not raw_bgr` es falso si `processor.process()` devuelve el mismo objeto → el stream `:8788/stream.mjpg` enviaría el JPEG original. | POR VERIFICAR (no vimos `process()`) | `webcam_core.py` L1253–1262 |
| 9 | **Entorno:** `onnxruntime` y `onnxruntime-gpu` instalados a la vez (se pueden pisar). `TensorrtExecutionProvider` aparece "disponible" pero no hay paquete `tensorrt` en el venv (puede haber DLLs del sistema: verificar); no es plug-and-play. | CONFIRMADO (pip list) | venv |
| 10 | **Las mediciones se contradicen:** VRAM 1.85–2.35 GB (auditoría 1) vs 680–750 MiB (reporte 2); el `nvidia-smi` se tomó con el swap apagado (`faceswap_enabled=false`, GPU al 9 % en estado P8). El "60 FPS" choca con `"fps": 30` en config: la cámara entrega 30. | CONFIRMADO | reportes |
| 11 | **22 ms para inswapper_128 me parece alto** para esa GPU (no lo puedo afirmar sin medir). Candidatos: modelo FP32, copias CPU↔GPU, contención con OBS/NVENC/Chrome, plan de energía. | POR VERIFICAR | — |

---

## 2. Qué trae el paquete

| Archivo | Para qué |
|---|---|
| `swap_quality.py` | Bloques: alineación idéntica a insightface, One-Euro + tracker con vencimiento, máscara de boca real, composición con oclusión, color LAB, pegado, envoltorio ONNX de XSeg, telemetría |
| `ai_faceswap_v2.py` | Mismo API que `FaceSwapEngine` + `last_applied`, `telemetry`, `draw_osd_if_enabled` |
| `test_swap_quality.py` | 17 pruebas con datos sintéticos (sin GPU ni modelos) |
| `bench_cpu.py` | Costo de CPU de los bloques a 2560×1440 |

### Qué midí aquí (datos sintéticos, 2 núcleos; **no son sus números**)

- Pruebas: **17/17 OK** (`python -I` y `pytest`).
- Suavizado One-Euro (ruido blanco de 1.5 px a 30 fps): jitter **1.49 → 0.67 px** (−55 %); error con movimiento rápido (≈7 caras/s) **1.48 → 3.57 px**. El "−70 %" que prometía el plan anterior no sale con parámetros que no metan retraso; el ruido real de SCRFD es distinto: **hay que medirlo con su video**.
- `paste_back` v2 reproduce el pegado de la v1 con diferencia **0** (máx. 0 niveles).
- Máscara: alfa en el borde del recorte **114 → 0**.
- Telemetría: con un swapper de 100 ms a 30 fps mide **9.4 caras nuevas/s y 65 % repetidas** mientras el video marca 27.8 fps. Así se ve el "60 FPS" que no es.
- CPU (1440p): camino crítico nuevo (alinear + componer + pegar) **2.1 ms** mediana; color LAB **2.1 ms** (dentro del worker); `INTER_CUBIC` cuesta **3.9 ms** frente a 1.8 ms de `INTER_LINEAR` al pegar; resize `INTER_AREA` 1.9 ms (solo en la detección completa).

---

## 3. Integración (pasos exactos)

1. Copiar `swap_quality.py` y `ai_faceswap_v2.py` a `engine/`. **No borrar `ai_faceswap.py`** (es la reversión).
2. `engine\venv\Scripts\python.exe -I test_swap_quality.py` → debe decir `17/17 pruebas OK`.
3. En `webcam_core.py`:
   - Cambiar el import a `from ai_faceswap_v2 import FaceSwapEngine`.
   - Donde se llame `ensure_models_loaded()`, pasar el config: `ensure_models_loaded(cfg)`.
   - En `push_raw_bgr`:
   ```python
   if cfg.get("faceswap_enabled") and self.faceswap.is_ready():
       out_bgr = self.faceswap.swap_frame(out_bgr, cfg)
       if self.faceswap.last_applied:
           jpeg_bytes = None            # arregla el hallazgo 8
       out_bgr = self.faceswap.draw_osd_if_enabled(out_bgr, cfg)
   ```
4. Revisar `processor.process()`: ¿devuelve el mismo objeto cuando no hay filtros? (hallazgo 8).
5. Desinstalar `onnxruntime` y dejar solo `onnxruntime-gpu`.
6. Subir la detección de errores: ahora salen como `WARNING` cada 5 s; mirar `session.log`.

### Claves nuevas de `config.json` (todas opcionales; el valor mostrado es el predeterminado)

| Clave | Valor | Qué hace / cómo revertir |
|---|---|---|
| `faceswap_roi_detect` | `true` | Detección en un recorte alrededor de la cara anterior. `false` = detección completa |
| `faceswap_det_size` / `faceswap_roi_size` | `640` / `320` | Entrada de SCRFD en detección completa / en ROI |
| `faceswap_full_every` | `60` | Detección completa cada N cuadros para re-centrar |
| `faceswap_smooth` | `true` | One-Euro sobre los 5 landmarks |
| `faceswap_smooth_min_cutoff` / `_beta` | `1.5` / `6.0` | Más `min_cutoff` = menos suavizado estático; más `beta` = menos retraso al moverse |
| `faceswap_ttl_frames` | `6` | Cuadros que se mantiene la cara sin detección antes de soltarla |
| `faceswap_preserve_mouth` | `false` → **probar `true`** | Deja pasar la boca real del operador (siempre al día) |
| `faceswap_mouth_strength` | `0.9` | 0 = no conserva boca |
| `faceswap_occlusion_protection` + `faceswap_occluder_path` | `false` + `""` | Usa un ONNX de oclusión (fase 2) |
| `faceswap_color_match` / `faceswap_color_strength` | `true` / `0.9` | Transferencia LAB entre la cara falsa y la real del mismo cuadro |
| `faceswap_edge_taper` | `0.06` | `0` = máscara actual (con el borde tenue) |
| `faceswap_interp` | `"linear"` | `"cubic"` pega más nítido pero cuesta ~2 ms más |
| `faceswap_swapper_path` | `""` | Ruta a otro `.onnx` de la familia inswapper (p. ej. `inswapper_128_fp16.onnx`) |
| `debug_osd` | `false` | Contador en pantalla: fps real, caras nuevas/s, % repetidas, ms p95 |

**Equivalente a la v1:** `roi_detect=false`, `smooth=false`, `preserve_mouth=false`, `color_match=false`, `edge_taper=0`. (Aun así detecta en cada cuadro y vence la cara.)

---

## 4. Protocolo de medición en vivo (el motor ENCENDIDO)

Guion de 60 s, mismo en cada prueba: 10 s quieto · 10 s giro de cabeza a ±30° · 10 s producto cruzando la cara · 10 s mano frente a la boca · 10 s hablando rápido · 10 s tapar y destapar una lámpara.

Para cada configuración (A = equivalente v1, B = F1 completa, C = B + oclusión) anotar, con `debug_osd=true`:
- OSD cada 10 s: fps, **caras nuevas/s**, **% repetidas**, `detect`, `swap`, `paste` (media y p95).
- `nvidia-smi dmon -s mu -d 1` en otra ventana: VRAM y uso de GPU.
- Grabar la salida de OBS y contar **errores visibles por minuto** (cara fantasma, contorno recto, boca rara, producto tapado por la cara, parpadeo de identidad).
- Latencia con cronómetro filmado (pantalla con ms, iPhone apuntando a ella, captura con ambos relojes).

**Criterios de aceptación de F1:** caras nuevas/s ≥ 27 con fps 30 · repetidas ≤ 10 % · `detect+mask+paste` p95 ≤ 10 ms · sin cara fantasma al taparse o salir de cuadro · sin contorno recto visible.

---

## 5. Fases (cada una con interruptor y reversión)

**F1 — hoy, sin modelos nuevos.** v2 con ROI, suavizado, vencimiento, taper, boca real y color. Reversión: banderas o el import viejo.

**F2 — oclusión (manos y producto).** Descargar un ONNX de oclusión (FaceFusion publica `xseg_1`, `xseg_2` —entrada 256×256— y `xseg_3`), ponerlo en `faceswap_occluder_path` y activar `faceswap_occlusion_protection`.
- **Verificar la polaridad** antes de transmitir: `FaceOccluder(path).keep_mask(crop)` con una foto con la mano delante, guardar el PNG. 1 = cara visible. Si sale invertido: `invert=True`.
- El código detecta solo si el modelo es NHWC o NCHW; esa parte está probada con un modelo de juguete, **no con XSeg real**.
- Costo esperado: una inferencia de 256² por cuadro en el hilo de cámara. **Medirla.**

**F3 — velocidad y modelo.**
a) `inswapper_128_fp16.onnx` en `faceswap_swapper_path` (v2 convierte la entrada según el tipo del modelo). Comparar ms de `swap`.
b) TensorRT FP16 (`FACESWAP_TRT=1`): requiere instalar `tensorrt` compatible con su CUDA; la primera carga compila el motor (minutos); normalmente ORT cae al siguiente proveedor si falla; confirmarlo en el log. Solo después de medir F1.
c) Swap a 256 px: candidato comercial `ghost_*_256` (Apache-2.0 según el README de Facefusion_comfyui; confirmar en la fuente). **No incluido:** necesita su propio preprocesado; el agente debe leer cómo FaceFusion lo hace. Comparar contra inswapper en ms, VRAM y similitud ArcFace.

**F4 — voz** (proceso aparte, cable virtual → OBS). Ver sección 7.

**F5 — cumplimiento:** etiqueta en OBS, identidad documentada, tabla de licencias firmada.

---

## 6. Licencias (resolver antes de vender)

| Componente | Lo que encontré | Acción |
|---|---|---|
| `inswapper_128`, `buffalo_l` (InsightFace) | Uso comercial requiere licencia aparte de InsightFace (wavespeed.ai); Facefusion_comfyui README: "InsightFace models: Non-commercial use" | Licencia comercial o cambiar de modelo |
| `hyperswap_1a_256` | ResearchRAIL (HF `AbrahamPJ/facefusion-mobile-models`) | No sirve para comercial |
| `gpen_bfr_256` (enhancer) | No comercial (misma fuente) | No usar |
| `ghost_1/2/3_256` | Apache-2.0 según el README de Facefusion_comfyui | Confirmar en el repo oficial |
| FaceFusion (software) | La ficha de HF dice licencia OpenRAIL-AS con restricciones de uso | Leer `LICENSE.md` del repo |
| XSeg (pesos) | Modelo de DeepFaceLab; un repo que lo usa está bajo GPL-3.0 | **POR VERIFICAR** licencia de los pesos |
| Código adaptado de Deep-Live-Cam | El encabezado dice "All Rights Reserved" | **POR VERIFICAR** la licencia del repo original antes de distribuir |

---

## 7. Voz (F4)

- **Seed-VC:** ~300 ms de retardo del algoritmo + ~100 ms del dispositivo (README del proyecto). El audio sale ~0.4–0.5 s después de la boca.
- Por eso el retardo va en el **VIDEO**, no en el audio: filtro *Retardo de render* en la fuente de video de OBS, igual a (latencia de audio − latencia de video).
- Calibrar con palmada: grabar en OBS, medir en un editor el desfase entre el golpe y el cierre de manos (ms), ajustar el filtro, repetir hasta ±40 ms.
- Medir con el swap corriendo: la voz y el swap comparten GPU y los 22 ms de `swap` pueden subir.

---

## 8. Lo que NO está verificado

- Todo se probó con **un disco de color y detector/swapper simulados**; ninguna cara real. La calidad visual, las constantes de la máscara de boca (`width_scale`, `height_ratio`) y los parámetros One-Euro hay que afinarlos mirando la salida.
- No probé insightface, onnxruntime-gpu, TensorRT ni XSeg reales.
- Los números de CPU son de una máquina de 2 núcleos; `bench_cpu.py` los mide en la suya.
- El hallazgo 1 (320 px) sale de leer el código y de cómo funciona SCRFD con modelos de entrada dinámica; confirmar con el `print` indicado.
