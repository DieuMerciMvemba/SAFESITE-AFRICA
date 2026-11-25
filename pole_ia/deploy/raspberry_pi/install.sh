#!/usr/bin/env bash
# Installation du service IA SafeSite sur Raspberry Pi 4 (Raspberry Pi OS 64 bits).
# Usage : depuis la racine du dépôt (dossier qui contient pole_ia/) :
#     bash pole_ia/deploy/raspberry_pi/install.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
VENV="$ROOT/.venv-safesite"
UNIT=/etc/systemd/system/safesite-ia.service
USER_NAME="$(id -un)"

echo "▶ Dossier du projet : $ROOT"
if [ "$(uname -m)" != "aarch64" ]; then
  echo "⚠️  Architecture $(uname -m) : un OS 64 bits (aarch64) est recommandé pour onnxruntime."
fi

sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip libgl1 libglib2.0-0

python3 -m venv "$VENV"
"$VENV/bin/pip" install --upgrade pip
"$VENV/bin/pip" install -r "$ROOT/pole_ia/deploy/raspberry_pi/requirements-pi.txt"

echo "▶ Vérification du modèle et des tests"
cd "$ROOT"
"$VENV/bin/python" -m unittest discover -s pole_ia/tests -t . 2>&1 | tail -3

echo "▶ Benchmark sur le Pi (30 exécutions par modèle)"
MODELS="pole_ia/models/safesite_yolov8n.onnx"
[ -f pole_ia/models/safesite_yolov8n_int8.onnx ] && MODELS="$MODELS pole_ia/models/safesite_yolov8n_int8.onnx"
"$VENV/bin/python" -m pole_ia.tools.benchmark --models $MODELS --runs 30 --out pole_ia/docs/benchmark

echo "▶ Service systemd"
sed -e "s#__ROOT__#$ROOT#g" -e "s#__VENV__#$VENV#g" -e "s#__USER__#$USER_NAME#g" \
    "$ROOT/pole_ia/deploy/raspberry_pi/safesite-ia.service" | sudo tee "$UNIT" > /dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now safesite-ia.service
sleep 5
curl -s http://127.0.0.1:5001/api/v1/ia/health || true
echo
echo "✅ Service IA installé. Journal : journalctl -u safesite-ia -f"
