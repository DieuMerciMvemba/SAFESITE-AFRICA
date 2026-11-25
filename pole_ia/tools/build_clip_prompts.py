"""
SafeSite Africa — Pôle IA
Prépare l'analyse de scène CLIP hors ligne (à lancer UNE fois sur un PC avec Internet).

    pip install open_clip_torch torch onnx
    python -m pole_ia.tools.build_clip_prompts --arch ViT-B-32 --pretrained laion2b_s34b_b79k

Produit dans pole_ia/models/ :
  * clip_image_encoder.onnx (encodeur d'image exporté)
  * clip_prompts.npz        (embeddings des descriptions ci-dessous)
Le Raspberry Pi n'a ensuite besoin que d'onnxruntime.

⚠️ Script non exécuté dans l'environnement de développement (téléchargement des
poids et torch requis). À valider lors de l'évaluation CLIP (voir docs/EVALUATION_CLIP.md).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

MODELS = Path(__file__).resolve().parents[1] / "models"

#: label technique → description en anglais (CLIP est entraîné en anglais)
PROMPTS = {
    "person_without_helmet": "a construction worker without a hard hat",
    "person_with_helmet": "a construction worker wearing a hard hat",
    "person_without_safety_vest": "a construction worker without a high visibility vest",
    "work_at_height_no_harness": "a worker on a scaffold or ladder without a safety harness",
    "work_at_height_with_harness": "a worker at height wearing a safety harness",
    "unprotected_hole": "an open excavation or hole without barriers on a construction site",
    "protected_hole": "an excavation surrounded by safety barriers",
    "fire_or_smoke": "fire or smoke on a construction site",
    "normal_site": "a safe construction site with workers wearing protective equipment",
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", default="ViT-B-32")
    ap.add_argument("--pretrained", default="laion2b_s34b_b79k")
    args = ap.parse_args(argv)
    import open_clip
    import torch

    model, _, _ = open_clip.create_model_and_transforms(args.arch, pretrained=args.pretrained)
    tokenizer = open_clip.get_tokenizer(args.arch)
    model.eval()
    with torch.no_grad():
        text = model.encode_text(tokenizer(list(PROMPTS.values())))
        text = text / text.norm(dim=-1, keepdim=True)

    class ImageEncoder(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, x):
            return self.m.encode_image(x)

    MODELS.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(ImageEncoder(model), torch.zeros(1, 3, 224, 224), str(MODELS / "clip_image_encoder.onnx"),
                      input_names=["image"], output_names=["embedding"], opset_version=14)
    np.savez(MODELS / "clip_prompts.npz", labels=np.array(list(PROMPTS.keys())), embeddings=text.numpy())
    print("✅ clip_image_encoder.onnx et clip_prompts.npz écrits dans", MODELS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
