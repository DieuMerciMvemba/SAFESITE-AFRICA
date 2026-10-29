"""
SafeSite Africa — Test du Modèle Vision ONNX
Laboratoire de test : pole_ia/test
"""

import os
import sys
import time
from pathlib import Path

# Assurer l'encodage UTF-8 pour la console Windows
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

import cv2
import numpy as np
import onnxruntime as ort

# 1. Chemins
CURRENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CURRENT_DIR.parent.parent
MODEL_PATH = PROJECT_ROOT / "pole_ia" / "models" / "safesite_yolov8n.onnx"

# Dictionnaire officiel des 10 classes du modèle
CLASSES = {
    0: 'Hardhat',
    1: 'Mask',
    2: 'NO-Hardhat',
    3: 'NO-Mask',
    4: 'NO-Safety Vest',
    5: 'Person',
    6: 'Safety Cone',
    7: 'Safety Vest',
    8: 'machinery',
    9: 'vehicle'
}

# Palette de couleurs distinctes par classe (format BGR pour OpenCV)
COLORS = {
    'Hardhat': (0, 200, 0),         # Vert vif
    'Safety Vest': (0, 230, 255),    # Jaune / Doré
    'Person': (255, 120, 0),         # Bleu ciel
    'NO-Hardhat': (0, 0, 255),       # Rouge vif (Infraction)
    'NO-Safety Vest': (0, 0, 220),   # Rouge sombre (Infraction)
    'machinery': (200, 50, 200),     # Violet
    'vehicle': (180, 100, 50),       # Bleu marine
    'Safety Cone': (0, 165, 255),    # Orange
    'Mask': (100, 255, 100),         # Vert clair
    'NO-Mask': (50, 50, 200)         # Rougeâtre
}

def letterbox(img, new_shape=(640, 640), color=(114, 114, 114)):
    """Redimensionnement en préservant le ratio d'aspect avec padding."""
    shape = img.shape[:2]  # [hauteur, largeur]
    r = min(new_shape[0] / shape[0], new_shape[1] / shape[1])
    new_unpad = int(round(shape[1] * r)), int(round(shape[0] * r))
    dw, dh = (new_shape[1] - new_unpad[0]) / 2, (new_shape[0] - new_unpad[1]) / 2

    if shape[::-1] != new_unpad:
        img = cv2.resize(img, new_unpad, interpolation=cv2.INTER_LINEAR)

    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    img_padded = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
    return img_padded, r, (dw, dh)

def preprocess(img_bgr):
    """Prétraitement pour le tenseur ONNX [1, 3, 640, 640] float32 normalisé."""
    img_pad, ratio, (dw, dh) = letterbox(img_bgr, new_shape=(640, 640))
    img_rgb = cv2.cvtColor(img_pad, cv2.COLOR_BGR2RGB)
    img_norm = img_rgb.astype(np.float32) / 255.0
    img_trans = np.transpose(img_norm, (2, 0, 1))  # HWC -> CHW
    input_tensor = np.expand_dims(img_trans, axis=0)  # [1, 3, 640, 640]
    return input_tensor, ratio, (dw, dh)

def postprocess(raw_output, orig_shape, ratio, pad, conf_thresh=0.25, iou_thresh=0.45):
    """
    Décodage de la sortie YOLOv8 [1, 14, 8400]
    Application de NMS et re-projection sur l'image d'origine.
    """
    orig_h, orig_w = orig_shape[:2]
    dw, dh = pad

    # raw_output[0] a la forme [1, 14, 8400] -> squeeze(0) donne [14, 8400] -> .T donne [8400, 14]
    preds = raw_output[0].squeeze(0).T

    boxes = []
    confidences = []
    class_ids = []

    for pred in preds:
        scores = pred[4:]  # 10 scores de classes
        class_id = int(np.argmax(scores))
        conf = float(scores[class_id])

        if conf >= conf_thresh:
            cx, cy, w, h = pred[0], pred[1], pred[2], pred[3]

            # Re-projection vers les coordonnées de l'image d'origine
            x1 = ((cx - w / 2) - dw) / ratio
            y1 = ((cy - h / 2) - dh) / ratio
            w_orig = w / ratio
            h_orig = h / ratio

            # Bornage dans les dimensions réelles
            x1 = max(0, min(orig_w - 1, x1))
            y1 = max(0, min(orig_h - 1, y1))
            w_orig = min(orig_w - x1, w_orig)
            h_orig = min(orig_h - y1, h_orig)

            boxes.append([int(x1), int(y1), int(w_orig), int(h_orig)])
            confidences.append(conf)
            class_ids.append(class_id)

    # Application de la Non-Maximum Suppression (NMS)
    indices = cv2.dnn.NMSBoxes(boxes, confidences, conf_thresh, iou_thresh)

    detections = []
    if len(indices) > 0:
        for i in indices.flatten():
            detections.append({
                "class_id": class_ids[i],
                "class_name": CLASSES.get(class_ids[i], "inconnu"),
                "confidence": confidences[i],
                "box": boxes[i]  # [x, y, w, h]
            })

    return detections

def draw_detections(img, detections):
    """Dessine les boîtes et étiquettes avec style professionnel."""
    annotated = img.copy()

    for det in detections:
        x, y, w, h = det["box"]
        label = f"{det['class_name']} {det['confidence'] * 100:.1f}%"
        color = COLORS.get(det["class_name"], (255, 255, 255))

        # Épaisseur proportionnelle à la taille de l'image
        thick = max(2, int(round(min(img.shape[:2]) / 300)))
        cv2.rectangle(annotated, (x, y), (x + w, y + h), color, thick)

        # Fond étiquette
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = max(0.5, thick * 0.25)
        (text_w, text_h), baseline = cv2.getTextSize(label, font, font_scale, 1)

        # Fond rectangle texte au-dessus de la boîte
        label_y = max(y - 5, text_h + 5)
        cv2.rectangle(annotated, (x, label_y - text_h - 4), (x + text_w + 6, label_y + baseline - 2), color, -1)
        cv2.putText(annotated, label, (x + 3, label_y - 2), font, font_scale, (0, 0, 0), 1, cv2.LINE_AA)

    return annotated

def main():
    print("=" * 60)
    print("🚀 SAFESITE AFRICA — BANC DE TEST DU MODÈLE ONNX")
    print("=" * 60)

    if not MODEL_PATH.exists():
        print(f"❌ Erreur : Modèle introuvable à {MODEL_PATH}")
        return

    print(f"📦 Chargement du modèle : {MODEL_PATH.name}...")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    session = ort.InferenceSession(str(MODEL_PATH), opts, providers=['CPUExecutionProvider'])
    input_name = session.get_inputs()[0].name

    # Benchmark sur un tenseur synthétique
    dummy = np.zeros((1, 3, 640, 640), dtype=np.float32)
    warmup_times = []
    for _ in range(5):
        t0 = time.perf_counter()
        session.run(None, {input_name: dummy})
        warmup_times.append((time.perf_counter() - t0) * 1000)
    avg_latency = np.median(warmup_times)
    print(f"⚡ Latence CPU moyenne : {avg_latency:.2f} ms ({1000 / avg_latency:.1f} FPS)")
    print("-" * 60)

    # Recherche des images de test
    image_files = sorted(list(CURRENT_DIR.glob("*.png")) + list(CURRENT_DIR.glob("*.jpg")))
    # Exclure les images de résultats précédentes
    image_files = [f for f in image_files if not f.stem.endswith("_resultat")]

    if not image_files:
        print(f"⚠️ Aucune image de test trouvée dans {CURRENT_DIR}")
        return

    print(f"🔍 {len(image_files)} image(s) détectée(s) pour le test :\n")

    for img_path in image_files:
        print(f"📸 Analyse de : {img_path.name}")
        img = cv2.imread(str(img_path))
        if img is None:
            print(f"  ❌ Erreur de lecture de l'image.")
            continue

        h, w = img.shape[:2]
        t0 = time.perf_counter()
        tensor, ratio, pad = preprocess(img)
        outputs = session.run(None, {input_name: tensor})
        detections = postprocess(outputs, (h, w), ratio, pad, conf_thresh=0.25, iou_thresh=0.45)
        dt = (time.perf_counter() - t0) * 1000

        print(f"  ⏱️  Temps total : {dt:.1f} ms | Détections trouvées : {len(detections)}")
        for d in detections:
            print(f"    • [{d['class_name']}] confiance: {d['confidence']*100:.1f}% à box: {d['box']}")

        # Générer et enregistrer l'image annotée
        annotated_img = draw_detections(img, detections)
        output_path = CURRENT_DIR / f"{img_path.stem}_resultat.png"
        cv2.imwrite(str(output_path), annotated_img)
        print(f"  💾 Résultat visuel enregistré : {output_path.name}\n")

    print("=" * 60)
    print("✅ Banc de test terminé avec succès !")
    print("=" * 60)

if __name__ == "__main__":
    main()
