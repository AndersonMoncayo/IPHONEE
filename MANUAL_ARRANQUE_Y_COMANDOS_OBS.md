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
