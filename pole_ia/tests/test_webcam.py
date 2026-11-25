"""
SafeSite Africa — Test Temps Réel sur Caméra Locale (Webcam)
Exécution : conda activate learning && python pole_ia/tests/test_webcam.py
"""

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

# Assurer l'encodage UTF-8 pour la console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import cv2
import onnxruntime as ort

# Ajouter la racine du projet au PYTHONPATH pour réutiliser les utilitaires d'inférence
CURRENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CURRENT_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pole_ia.test.test_model import (
    MODEL_PATH,
    draw_detections,
    postprocess,
    preprocess,
)

WINDOW_NAME = "SafeSite Africa - Detection Temps Reel (ONNX)"
CAPTURES_DIR = CURRENT_DIR / "captures"
VIOLATION_CLASSES = {"NO-Hardhat", "NO-Safety Vest"}
COMPLIANT_CLASSES = {"Hardhat", "Safety Vest"}


def open_camera(camera_index: int, width: int, height: int) -> cv2.VideoCapture:
    """Ouvre la webcam Windows (DirectShow en priorité, puis backend par défaut)."""
    backends = [cv2.CAP_DSHOW, cv2.CAP_ANY] if sys.platform.startswith("win") else [cv2.CAP_ANY]

    for backend in backends:
        cap = cv2.VideoCapture(camera_index, backend)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            ret, _ = cap.read()
            if ret:
                return cap
        cap.release()

    raise RuntimeError(
        f"Impossible d'ouvrir la caméra (index={camera_index}). "
        "Vérifiez qu'elle est branchée, autorisée dans Windows et non utilisée par une autre application."
    )


def draw_hud(frame, detections, latency_ms: float, fps: float, last_capture: str | None):
    """Affiche un bandeau d'état HSE, FPS, latence et raccourcis clavier."""
    h, w = frame.shape[:2]
    detected_names = {d["class_name"] for d in detections}

    if detected_names & VIOLATION_CLASSES:
        violations = sorted(detected_names & VIOLATION_CLASSES)
        status_text = f"ALERTE HSE : {', '.join(violations)}"
        banner_color = (0, 0, 200)
    elif detected_names & COMPLIANT_CLASSES:
        status_text = "EPI CONFORME DETECTE"
        banner_color = (0, 160, 0)
    else:
        status_text = "SURVEILLANCE ACTIVE"
        banner_color = (60, 60, 60)

    # Bandeau supérieur semi-transparent
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, 44), banner_color, -1)
    cv2.rectangle(overlay, (0, h - 30), (w, h), (25, 25, 25), -1)
    cv2.addWeighted(overlay, 0.78, frame, 0.22, 0, frame)

    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(frame, status_text, (12, 29), font, 0.7, (255, 255, 255), 2, cv2.LINE_AA)

    perf_text = f"FPS: {fps:.1f} | {latency_ms:.0f} ms | Obj: {len(detections)}"
    (pw, _), _ = cv2.getTextSize(perf_text, font, 0.58, 2)
    cv2.putText(frame, perf_text, (w - pw - 12, 28), font, 0.58, (255, 255, 255), 2, cv2.LINE_AA)

    hint = "[Q / ESC] Quitter   |   [S] Capturer une preuve"
    if last_capture:
        hint += f"   |   Derniere capture : {last_capture}"
    cv2.putText(frame, hint, (12, h - 9), font, 0.5, (220, 220, 220), 1, cv2.LINE_AA)

    return frame


def run_webcam_test(camera_index: int, conf_thresh: float, iou_thresh: float, width: int, height: int):
    """Lance la boucle d'inférence temps réel sur le flux webcam."""
    print("=" * 65)
    print("SAFESITE AFRICA — TEST TEMPS REEL SUR CAMERA")
    print("=" * 65)

    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"Modèle ONNX introuvable : {MODEL_PATH}")

    print(f"Chargement du modèle : {MODEL_PATH}")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    session = ort.InferenceSession(str(MODEL_PATH), opts, providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name

    print(f"Ouverture de la caméra (index={camera_index})...")
    cap = open_camera(camera_index, width, height)
    print("Caméra prête ! Appuyez sur 'Q' ou 'ESC' dans la fenêtre vidéo pour quitter, 'S' pour capturer.")

    last_capture_name = None
    fps_smooth = 0.0

    try:
        while True:
            t_loop_start = time.perf_counter()
            ret, frame = cap.read()
            if not ret or frame is None:
                print("Flux caméra interrompu.")
                break

            t_inf_start = time.perf_counter()
            tensor, ratio, pad = preprocess(frame)
            outputs = session.run(None, {input_name: tensor})
            detections = postprocess(
                outputs,
                frame.shape[:2],
                ratio,
                pad,
                conf_thresh=conf_thresh,
                iou_thresh=iou_thresh,
            )
            latency_ms = (time.perf_counter() - t_inf_start) * 1000.0

            annotated = draw_detections(frame, detections)

            loop_dt = max(time.perf_counter() - t_loop_start, 1e-6)
            instant_fps = 1.0 / loop_dt
            fps_smooth = instant_fps if fps_smooth == 0.0 else (0.85 * fps_smooth + 0.15 * instant_fps)

            annotated = draw_hud(annotated, detections, latency_ms, fps_smooth, last_capture_name)
            cv2.imshow(WINDOW_NAME, annotated)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), ord("Q"), 27):  # q, Q ou ESC
                break
            if key in (ord("s"), ord("S")):
                CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
                filename = f"capture_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
                out_path = CAPTURES_DIR / filename
                cv2.imwrite(str(out_path), annotated)
                last_capture_name = filename
                print(f"Capture sauvegardée : {out_path}")

            # Arrêter proprement si l'utilisateur ferme la fenêtre avec la croix
            if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()
        print("Caméra libérée et fenêtre fermée proprement.")


def parse_args():
    parser = argparse.ArgumentParser(description="Test en direct du modèle SafeSite ONNX via webcam.")
    parser.add_argument("--camera", type=int, default=0, help="Index de la caméra (défaut: 0)")
    parser.add_argument("--conf", type=float, default=0.35, help="Seuil de confiance (défaut: 0.35)")
    parser.add_argument("--iou", type=float, default=0.45, help="Seuil IoU NMS (défaut: 0.45)")
    parser.add_argument("--width", type=int, default=1280, help="Largeur souhaitée (défaut: 1280)")
    parser.add_argument("--height", type=int, default=720, help="Hauteur souhaitée (défaut: 720)")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    try:
        run_webcam_test(args.camera, args.conf, args.iou, args.width, args.height)
    except Exception as exc:
        print(f"Erreur : {exc}")
        sys.exit(1)

