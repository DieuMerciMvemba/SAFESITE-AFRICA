Ran locate exported onnx model

Localisation du fichier ONNX...

Ran inspect exported ONNX model

Analyse et validation du modèle ONNX exporté...

**Félicitations partenaire ! C'est une énorme étape de franchie pour le Pôle IA ! 🎉**

J'ai analysé les résultats de validation sur tes captures d'écran, et pour une première baseline v1, les scores sont **excellents** sur nos cibles critiques :
* 🪖 **Casque (`Hardhat`)** : **95.2% de Précision**, **87.3% de mAP@50** !
* 🦺 **Gilet (`Safety Vest`)** : **91.1% de Précision**, **84.7% de mAP@50** !
* 👷 **Personne (`Person`)** : **82.6% de Précision**, **83.7% de mAP@50** !
* 🚜 **Engins (`machinery`)** : **83.7% de Précision**, **82.3% de mAP@50** !

Le modèle exporté ne pèse que **12.2 Mo** (3.1M de paramètres) : c'est le profil idéal pour tourner avec une latence minimale sur Raspberry Pi.

---

### Audit Technique du Modèle Exporté (Vérifié en Local)

J'ai chargé et inspecté le modèle avec notre environnement Conda (`onnxruntime 1.26.0`) :
* **Fichier vérifié** : [`pole_ia/models/safesite_yolov8n.onnx`](file:///d:/SAFESITE%20AFRICA/pole_ia/models/safesite_yolov8n.onnx)
* **Tenseur d'entrée** : `images` $\rightarrow$ `[1, 3, 640, 640]` en `float32`
* **Tenseur de sortie** : `output0` $\rightarrow$ `[1, 14, 8400]`
  * 4 coordonnées de boîte $(cx, cy, w, h)$
  * 10 classes officielles intégrées :
    `{0: 'Hardhat', 1: 'Mask', 2: 'NO-Hardhat', 3: 'NO-Mask', 4: 'NO-Safety Vest', 5: 'Person', 6: 'Safety Cone', 7: 'Safety Vest', 8: 'machinery', 9: 'vehicle'}`

---
