#!/usr/bin/env bash
# Instalador do locate-my-pc. Rode com sudo a partir deste diretório:
#   sudo ./install.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "== instalando daemon em /opt/locate-my-pc =="
install -Dm755 "$DIR/locate-my-pc.py" /opt/locate-my-pc/locate-my-pc.py

echo "== instalando serviço systemd =="
install -Dm644 "$DIR/locate-my-pc.service" /etc/systemd/system/locate-my-pc.service

echo "== preparando /etc/locate-my-pc =="
mkdir -p /etc/locate-my-pc
chmod 700 /etc/locate-my-pc

# dependência da webcam
if ! command -v fswebcam >/dev/null && ! command -v ffmpeg >/dev/null; then
  echo "== instalando fswebcam (captura da webcam) =="
  apt-get update -qq && apt-get install -y fswebcam || echo "!! instale manualmente: apt install fswebcam"
fi

systemctl daemon-reload

if [ ! -f /etc/locate-my-pc/tracker.env ]; then
  install -m600 "$DIR/tracker.env.example" /etc/locate-my-pc/tracker.env
  echo
  echo ">>> FALTA CONFIGURAR:"
  echo ">>>   sudo nano /etc/locate-my-pc/tracker.env   (token + chat_id)"
  echo ">>> depois:"
  echo ">>>   sudo systemctl enable --now locate-my-pc"
  echo ">>>   journalctl -u locate-my-pc -f   (acompanhar)"
else
  systemctl restart locate-my-pc 2>/dev/null || true
  echo ">> tracker.env já existe; serviço (re)iniciado se habilitado."
fi
