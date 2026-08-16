# locate-my-pc — anti-furto / "Find My" via Telegram

Serviço para o **próprio** notebook GIANOTE que, ao ligar, envia um relatório pro Telegram
(IP, rede, localização aproximada, foto da webcam, data/hora, usuário) e permite
**localizar remotamente** mandando um comando pro bot.

> ⚠️ **Uso legítimo apenas no seu próprio dispositivo** (recuperação de furto/perda), como o
> Find My/Prey. Não use para vigiar terceiros — captura de webcam/localização sem consentimento
> do usuário do equipamento pode ser ilegal.

---

## O que ele faz

**Ao ligar (boot):** manda uma mensagem com foto contendo:
- 🕒 data/hora · 👤 usuário logado · 🔋 bateria
- 🌐 IP público + provedor · 🏠 IP local · 📶 WiFi (SSID/BSSID)
- 📍 localização (por IP, nível cidade — ou por WiFi se configurar chave Google)
- 📷 foto da webcam

**Amostragem periódica (trajeto):** a cada `SAMPLE_MINUTES` (default 30) grava a **posição** (sem foto) — mostra o note se movendo com o tempo.

**Buffer offline:** sem internet, o report é **guardado numa fila local** (`/var/lib/locate-my-pc/queue/`) e **enviado ao reconectar** — **todos** os pendentes, do mais antigo p/ o mais novo, com a **hora real** de cada um (marcados "⏳ atrasado"). Captura o furto mesmo se o note ligar offline.

**Gancho p/ servidor:** se `SERVER_INGEST_URL` estiver setado, cada report é **POSTado (JSON)** pro endpoint além do Telegram (base p/ o histórico n8n → Postgres → Grafana).

**Comandos no Telegram** (só respondem ao SEU chat_id):
| Comando | Ação |
|---------|------|
| `/locate` `/find` | relatório completo + foto |
| `/photo` | só a foto da webcam |
| `/ip` `/net` | IP público/local + WiFi + localização |
| `/screenshot` | captura a tela (Wayland/X) |
| `/ip` `/net` | IP público/local + WiFi + localização |
| `/status` | uptime, usuário, bateria, fila |
| `/lock` | 🚨 bloqueia a tela |
| `/alarm` | 🚨 toca alarme alto |
| `/message` | 🚨 mostra aviso em tela |
| `/help` | lista de comandos |

---

## Instalação

### 1. Criar/escolher o bot do Telegram
- Abra o **@BotFather** → `/newbot` → guarde o **token** (`123456:ABC...`).
  *(ou reúse o bot do homelab — mas um bot dedicado é mais limpo: se o note for levado, o token vazado não compromete os alertas do homelab.)*
- Descubra seu **chat_id**: mande qualquer msg pro bot e abra
  `https://api.telegram.org/bot<TOKEN>/getUpdates` → campo `chat.id`. (ou use **@userinfobot**.)

### 2. Instalar o serviço
```bash
cd scripts/locate-my-pc
sudo ./install.sh
sudo nano /etc/locate-my-pc/tracker.env     # cole token + chat_id
sudo systemctl enable --now locate-my-pc
journalctl -u locate-my-pc -f               # acompanhar
```
O instalador copia o daemon pra `/opt/locate-my-pc/`, instala o serviço, garante `fswebcam`
e cria `/etc/locate-my-pc/tracker.env` (chmod 600).

### 3. Testar
- No Telegram, mande `/status` e `/locate` pro bot.
- Reinicie o note: deve chegar o relatório de "LIGADO (boot)".

---

## Localização mais precisa (opcional)
Por padrão usa **geolocalização por IP** (nível cidade). Para precisão de rua (por WiFi):
1. Habilite a **Geolocation API** no Google Cloud e gere uma **API key**.
2. Ponha em `GOOGLE_GEOLOCATION_KEY` no `tracker.env` e reinicie o serviço.
O daemon passa a mandar os BSSIDs WiFi vistos pra API e retorna lat/long com raio (~metros).

---

## Segurança e limitações (honestas)
- **Segredos:** token/chat_id ficam só em `/etc/locate-my-pc/tracker.env` (root, 600), **fora do git** (`.gitignore`). Se o note for **furtado**, alguém com acesso root local pode extrair o token → por isso **use bot dedicado** e, em caso de furto, **revogue o token no BotFather**.
- **LED da webcam:** acende ao capturar (hardware) — um ladrão vê um flash. Não dá pra esconder no Linux.
- **Nível OS, não firmware:** se formatarem/reinstalarem o SO, o tracker some. Não há persistência em firmware (isso exigiria recursos de BIOS/Absolute que o hardware não expõe livremente).
- **Precisa de internet:** o relatório de boot só envia com rede; sem internet ele falha em silêncio e volta a responder quando reconectar (o `/locate` funciona quando online).
- **Roda como root** (necessário p/ webcam + rede na tela de login) e sobe via `systemd` após `network-online`.
- **Autorização:** o daemon só **age** em comandos vindos do seu `chat_id` e só **envia** pra ele.

---

## Arquivos
| Arquivo | Papel |
|---------|-------|
| `locate-my-pc.py` | daemon (relatório de boot + polling de comandos) |
| `locate-my-pc.service` | unit systemd (root, após network-online, restart always) |
| `tracker.env.example` | template dos segredos → copiar p/ `/etc/locate-my-pc/tracker.env` |
| `install.sh` | instalador (copia daemon, serviço, deps) |
| `.gitignore` | bloqueia `tracker.env` real |

## Desinstalar
```bash
sudo systemctl disable --now locate-my-pc
sudo rm -rf /opt/locate-my-pc /etc/locate-my-pc /etc/systemd/system/locate-my-pc.service
sudo systemctl daemon-reload
```

---

## Implementado nesta versão
- ✅ **Buffer offline** — sem rede, report vai p/ `/var/lib/locate-my-pc/queue/` e é **enviado ao reconectar** (todos, mais antigos primeiro, marcados "⏳ atrasado", com a hora real). Teto `QUEUE_MAX=60`.
- ✅ **Amostragem periódica** (`SAMPLE_MINUTES`, default 30) — posição sem foto p/ trajeto.
- ✅ **Gancho p/ servidor** — `post_to_server()` POSTa o JSON em `SERVER_INGEST_URL` (no-op se vazio). Falta só o lado servidor (abaixo).

## Próximos passos / ideias

### Histórico de localização em Postgres (essentia) + visualização
O **cliente já está pronto** (o daemon POSTa o JSON quando `SERVER_INGEST_URL` está setado). Falta o **lado servidor**:

- **Ingest:** **webhook n8n** (via `hooks.bygianotto.com.br`, já existe sem auth por design) que recebe o JSON e faz `INSERT` numa tabela `gianote_tracking`. Depois, setar `SERVER_INGEST_URL`/`SERVER_INGEST_TOKEN` no `tracker.env`.
  - Colunas: `ts, trigger (boot|locate|sample), public_ip, isp, local_ips, wifi, lat, lon, accuracy, source (wifi|ip), city, region, country, user, battery` (campos = chaves do JSON que o daemon manda).
  - Postgres já roda em essentia (`127.0.0.1:5432`); n8n conecta pela DNS interna do Docker (`postgres`).
- **Visualização:** **dashboard Grafana** (já rodando) com datasource Postgres + painel **Geomap** (rastro no mapa) + tabela — **atrás do Cloudflare Access**. *Alternativa:* site próprio (FastAPI + Leaflet).
- **Fotos:** o POST atual manda só JSON (sem a foto). P/ guardar fotos no servidor: mandar como multipart/base64 e servir de um dir (URL) — ou deixar foto só no Telegram.
- **Privacidade:** histórico de localização do próprio note → **nunca expor público**, proteger com Access, retenção (ex.: apagar > 90 dias).

### Renomear para "Locate My PC"
Rebrand do projeto: `locate-my-pc` → **"Locate My PC"**. Afeta: nome do serviço (`locate-my-pc.service`), paths (`/opt/locate-my-pc`, `/etc/locate-my-pc/`), rótulo nas mensagens e, se quiser, o diretório no repo. Fazer junto de uma versão (migração do `tracker.env` + `systemctl` rename) pra não quebrar a instalação atual.
