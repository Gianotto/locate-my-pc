# Locate My PC — servidor (essentia)

Recebe os reports do tracker (`gianote-tracker`/Locate My PC) e serve o **histórico
num mapa**. Roda em essentia como stack Docker isolada (Postgres dedicado + app FastAPI),
atrás do Cloudflare Tunnel em **`locate.bygianotto.com.br`** com **Cloudflare Access**.

## Componentes
- `db` — Postgres 16 dedicado (volume `locate-db`), tabela `tracks` (ver `initdb/01-schema.sql`).
- `app` — FastAPI: `POST /ingest` (Bearer token) grava; `GET /` mostra mapa+tabela; `GET /api/points` JSON. Bind `127.0.0.1:8090`.

## Deploy (em essentia — não precisa sudo, gianotto está no grupo docker)
```bash
cd ~/locate-my-pc
cp .env.example .env
sed -i "s/troque_por_senha_forte/$(openssl rand -hex 24)/" .env
sed -i "s/troque_por_token_forte/$(openssl rand -hex 24)/" .env
docker compose up -d --build
curl -s localhost:8090/health          # -> ok
```

## Cloudflare (precisa de você)
1. **Tunnel** — em `/etc/cloudflared/config.yml` (sudo), adicionar antes do `- service: http_status:404`:
   ```yaml
     - hostname: locate.bygianotto.com.br
       service: http://localhost:8090
   ```
   e a rota DNS: `cloudflared tunnel route dns <TUNNEL> locate.bygianotto.com.br` (ou CNAME no dashboard). Depois `sudo systemctl restart cloudflared`.
2. **Access** (Zero Trust dashboard → Access → Applications):
   - App **self-hosted**, domínio `locate.bygianotto.com.br`.
   - Policy **Allow** → Emails → `gianotto@gmail.com`.
   - **Bypass p/ o ingest:** adicionar caminho/app `locate.bygianotto.com.br/ingest` com policy **Bypass** (Everyone) — o tracker POSTa sem identidade Access, protegido pelo Bearer token.

## Ligar o tracker (no note GIANOTE)
No `/etc/gianote-tracker/tracker.env` (sudo):
```
SERVER_INGEST_URL=https://locate.bygianotto.com.br/ingest
SERVER_INGEST_TOKEN=<o mesmo INGEST_TOKEN do .env do servidor>
```
`sudo systemctl restart gianote-tracker`. A partir daí cada report (boot/sample/locate)
também vai pro banco e aparece no mapa.

## Operar
- Logs: `docker compose logs -f app`
- Backup do banco: incluir no `backup-postgres.sh` (ou `docker exec locate-my-pc-db-1 pg_dump -U locate locate`).
- Retenção (privacidade): `DELETE FROM tracks WHERE ts < now() - interval '90 days';` (cron).
- Parar/remover: `docker compose down` (mantém dados) / `down -v` (apaga o volume).
