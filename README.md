# Locate My PC

Anti-furto / "Find My" self-hosted para notebooks Linux. Dois componentes:

- **`client/`** — agente systemd que roda no notebook: ao **ligar**, **periodicamente** e **sob comando** envia IP, rede, **localização** (WiFi ~25m via Google, ou IP), **foto da webcam**, usuário e bateria pro **Telegram**. Tem **buffer offline** (guarda sem rede, envia ao reconectar) e opcionalmente **POSTa cada report pro servidor**.
- **`server/`** — stack **Docker** (Postgres dedicado + app FastAPI) que recebe os reports e serve o **histórico num mapa** (Leaflet), atrás de **Cloudflare Access** em `locate.bygianotto.com.br`.

## Uso rápido
- Cliente: ver [`client/README.md`](client/README.md) (bot Telegram + `install.sh`).
- Servidor: ver [`server/README.md`](server/README.md) (`docker compose up -d --build`).

Comandos no Telegram: `/locate` `/photo` `/ip` `/status` `/help`.
