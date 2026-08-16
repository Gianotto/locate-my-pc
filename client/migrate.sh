#!/usr/bin/env bash
# Migra a instalação gianote-tracker -> locate-my-pc E instala o código novo.
# Rode com sudo a partir deste diretório:  sudo ./migrate.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "== parando serviço antigo (se existir) =="
systemctl disable --now gianote-tracker 2>/dev/null || true

echo "== instalando daemon + serviço (locate-my-pc) =="
install -Dm755 "$DIR/locate-my-pc.py" /opt/locate-my-pc/locate-my-pc.py
install -Dm644 "$DIR/locate-my-pc.service" /etc/systemd/system/locate-my-pc.service

echo "== migrando config e fila offline =="
mkdir -p /etc/locate-my-pc && chmod 700 /etc/locate-my-pc
if [ -f /etc/gianote-tracker/tracker.env ] && [ ! -f /etc/locate-my-pc/tracker.env ]; then
  cp -a /etc/gianote-tracker/tracker.env /etc/locate-my-pc/tracker.env
  echo "   tracker.env migrado"
fi
if [ -d /var/lib/gianote-tracker/queue ]; then
  mkdir -p /var/lib/locate-my-pc
  cp -a /var/lib/gianote-tracker/queue /var/lib/locate-my-pc/ 2>/dev/null || true
fi

echo "== dependências (screenshot/notify/som) =="
command -v gnome-screenshot >/dev/null || apt-get install -y gnome-screenshot 2>/dev/null || echo "   (instale gnome-screenshot p/ /screenshot)"

echo "== removendo o antigo (mantém /etc/gianote-tracker como backup) =="
rm -f /etc/systemd/system/gianote-tracker.service
rm -rf /opt/gianote-tracker

systemctl daemon-reload
systemctl enable --now locate-my-pc

echo
echo ">> Pronto. Serviço agora é 'locate-my-pc'."
echo ">>   systemctl status locate-my-pc"
echo ">>   journalctl -u locate-my-pc -f"
echo ">> Depois de validar, remova o backup: sudo rm -rf /etc/gianote-tracker /var/lib/gianote-tracker"
