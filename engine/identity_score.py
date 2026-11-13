"""
identity_score.py - mide que tan "identico" al objetivo sale el swap (similitud ArcFace).

Compara la cara de cada cuadro de un video contra la foto objetivo con el mismo
modelo que usa el motor (buffalo_l / w600k_r50). Es una MEDIDA, no un juicio:
no existe un umbral universal; sirve para comparar A contra B y contra la
entrada SIN swap (linea base).

Uso (en el venv del engine):
  python -I identity_score.py --target frames_audit_12.jpg --video salida_con_swap.mp4
  python -I identity_score.py --target frames_audit_12.jpg --video salida_con_swap.mp4 --baseline entrada_sin_swap.mp4
Graba la salida de OBS (con swap) y, aparte, la entrada sin swap, con el mismo guion de 60 s.
"""
from __future__ import annotations

import argparse
import sys
from typing import Dict, List, Optional

import numpy as np


def summarize(sims: List[float], n_frames: int) -> Dict[str, float]:
    """Resumen de similitudes por cuadro (n_frames = cuadros muestreados)."""
    out: Dict[str, float] = {"frames": float(n_frames), "con_cara_%": 100.0 * len(sims) / max(n_frames, 1)}
    if not sims:
        return out
    a = np.asarray(sims, dtype=np.float64)
    out.update({"media": float(a.mean()), "mediana": float(np.median(a)), "p10": float(np.percentile(a, 10)),
                "p90": float(np.percentile(a, 90)), "desv": float(a.std())})
    for th in (0.3, 0.4, 0.5, 0.6):
        out[f">={th}_%"] = 100.0 * float((a >= th).mean())
    return out


def score_video(app, target_emb: np.ndarray, path: str, every: int) -> Dict[str, float]:
    import cv2

    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise SystemExit(f"No se pudo abrir {path}")
    sims: List[float] = []
    n = i = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        i += 1
        if i % every:
            continue
        n += 1
        faces = app.get(frame)
        if faces:
            f = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            sims.append(float(np.dot(target_emb, f.normed_embedding)))
    cap.release()
    return summarize(sims, n)


def show(title: str, r: Dict[str, float]) -> None:
    print(f"\n== {title} ==")
    for k, v in r.items():
        print(f"  {k:<12} {v:8.3f}" if not k.endswith("%") else f"  {k:<12} {v:7.1f} %")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, help="foto de la identidad objetivo")
    ap.add_argument("--video", required=True, help="grabacion de la salida (con swap)")
    ap.add_argument("--baseline", help="grabacion de la entrada SIN swap (opcional)")
    ap.add_argument("--every", type=int, default=5, help="analizar 1 de cada N cuadros")
    a = ap.parse_args(argv)

    import cv2
    import insightface

    app = insightface.app.FaceAnalysis(name="buffalo_l", allowed_modules=["detection", "recognition"],
                                       providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(640, 640))
    img = cv2.imread(a.target)
    faces = app.get(img) if img is not None else []
    if not faces:
        print("No se detecto cara en la foto objetivo.")
        return 2
    t = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])).normed_embedding
    show("SALIDA con swap vs objetivo", score_video(app, t, a.video, a.every))
    if a.baseline:
        show("ENTRADA sin swap vs objetivo (linea base)", score_video(app, t, a.baseline, a.every))
        print("\nSi la media de la salida no supera claramente a la linea base, el swap no esta acercando la identidad.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
