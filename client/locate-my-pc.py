#!/usr/bin/env python3
"""
locate-my-pc — anti-furto / "Find My" do notebook GIANOTE.

Comportamento:
  1) Ao iniciar (boot), envia um relatório: IP local/público, rede WiFi (SSID/BSSID),
     geolocalização (WiFi via Google, ou IP), foto da webcam, data/hora, usuário.
  2) Amostragem periódica de posição (sem foto) a cada SAMPLE_MINUTES — dá o trajeto.
  3) Buffer offline: se não houver rede, o report é gravado numa fila local e
     ENVIADO ao reconectar (todos, do mais antigo p/ o mais novo, com a hora real).
  4) Escuta comandos no Telegram (long-poll) e responde SÓ ao chat autorizado:
        /locate /find -> relatório completo + foto
        /photo        -> só a foto
        /ip (=/net)   -> IP público/local + WiFi + localização
        /status       -> uptime, usuário, bateria
        /help
  5) Gancho p/ servidor: se SERVER_INGEST_URL estiver setado, cada report é
     POSTado (JSON) pro endpoint (futuro: n8n -> Postgres em essentia).

Config via ambiente (ver tracker.env.example): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
  GOOGLE_GEOLOCATION_KEY, WEBCAM_DEVICE, HOSTNAME_LABEL, SAMPLE_MINUTES,
  SERVER_INGEST_URL, SERVER_INGEST_TOKEN, QUEUE_DIR.

Roda como serviço systemd (root) — ver locate-my-pc.service.
"""
import os
import sys
import json
import time
import base64
import shutil
import socket
import tempfile
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
GEO_KEY = os.environ.get("GOOGLE_GEOLOCATION_KEY", "").strip()
WEBCAM = os.environ.get("WEBCAM_DEVICE", "/dev/video0")
LABEL = os.environ.get("HOSTNAME_LABEL", "").strip() or socket.gethostname()
API = f"https://api.telegram.org/bot{TOKEN}"

# offline buffer + amostragem + servidor
QUEUE_DIR = os.environ.get("QUEUE_DIR", "/var/lib/locate-my-pc/queue")
QUEUE_MAX = 60  # teto de itens na fila (descarta os mais antigos)
SAMPLE_INTERVAL = int(os.environ.get("SAMPLE_MINUTES", "30")) * 60  # 0 = desliga amostragem
SERVER_INGEST_URL = os.environ.get("SERVER_INGEST_URL", "").strip()
SERVER_INGEST_TOKEN = os.environ.get("SERVER_INGEST_TOKEN", "").strip()

if not TOKEN or not CHAT_ID:
    print("ERRO: defina TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID", file=sys.stderr)
    sys.exit(1)

TRIGGER_LABEL = {"boot": "LIGADO (boot)", "locate": "SOLICITADO (/locate)",
                 "log": "LOG (keepalive)"}


def sh(cmd, timeout=25):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip()
    except Exception:
        return ""


# ---------------- coleta ----------------
def local_ips():
    return sh("ip -brief -4 addr show scope global 2>/dev/null") or "(sem IP local)"


def public_ip_geo():
    raw = sh("curl -s --max-time 12 http://ip-api.com/json/?fields=status,country,regionName,city,lat,lon,isp,query")
    try:
        d = json.loads(raw)
        if d.get("status") == "success":
            return d
    except Exception:
        pass
    return {}


def wifi_geo():
    """Geolocalização por WiFi (Google) — manda só os ~40 APs mais fortes."""
    if not GEO_KEY:
        return None
    scan = sh("nmcli -t -f BSSID,SIGNAL dev wifi list 2>/dev/null")
    aps = []
    for line in scan.splitlines():
        parts = line.rsplit(":", 1)
        if len(parts) == 2:
            try:
                sig = int(parts[1])
            except ValueError:
                continue
            aps.append((sig, {"macAddress": parts[0].replace("\\:", ":"),
                              "signalStrength": int(sig / 2 - 100)}))
    if len(aps) < 2:
        return None
    aps.sort(key=lambda x: x[0], reverse=True)
    top = [a[1] for a in aps[:40]]
    body = json.dumps({"considerIp": False, "wifiAccessPoints": top}).encode()
    req = urllib.request.Request(
        f"https://www.googleapis.com/geolocation/v1/geolocate?key={GEO_KEY}",
        data=body, headers={"Content-Type": "application/json"})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=15).read().decode())
        loc = d.get("location")
        if loc:
            return {"lat": loc["lat"], "lon": loc["lng"], "acc": round(d.get("accuracy", 0))}
    except Exception:
        pass
    return None


def wifi_info():
    active = sh("nmcli -t -f ACTIVE,SSID,BSSID,SIGNAL dev wifi 2>/dev/null | grep '^yes' | head -1")
    if not active:
        active = sh("nmcli -t -f NAME,TYPE,DEVICE con show --active 2>/dev/null | head -3 | paste -sd' | ' -")
    return active or "(rede não identificada)"


def logged_users():
    who = sh("who 2>/dev/null")
    sessions = sh("loginctl list-sessions --no-legend 2>/dev/null | awk '{print $3}' | sort -u | paste -sd, -")
    return who or (f"usuários com sessão: {sessions}" if sessions else "(ninguém logado / tela de login)")


def battery():
    return sh("cat /sys/class/power_supply/BAT0/capacity 2>/dev/null") or "?"


def take_photo():
    out = tempfile.NamedTemporaryFile(prefix="gianote-cam-", suffix=".jpg", delete=False).name
    if shutil.which("fswebcam"):
        sh(f"fswebcam -q -d {WEBCAM} -r 1280x720 -S 20 --no-banner {out}", timeout=30)
    elif shutil.which("ffmpeg"):
        sh(f"ffmpeg -y -f v4l2 -i {WEBCAM} -frames:v 1 -ss 0.7 {out} 2>/dev/null", timeout=30)
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        return out
    try:
        os.remove(out)
    except OSError:
        pass
    return None


# ---------------- registro (dict) ----------------
def collect(trigger):
    """Monta o registro estruturado (usado p/ Telegram, fila e servidor)."""
    geo = public_ip_geo()
    wg = wifi_geo()
    if wg:
        lat, lon, acc, src = wg["lat"], wg["lon"], wg.get("acc"), "wifi"
    elif geo:
        lat, lon, acc, src = geo.get("lat"), geo.get("lon"), None, "ip"
    else:
        lat = lon = acc = src = None
    now = datetime.now()
    return {
        "ts": now.isoformat(timespec="seconds"),
        "ts_human": now.strftime("%d/%m/%Y %H:%M:%S"),
        "trigger": trigger,
        "hostname": LABEL,
        "user": (logged_users().splitlines() or ["?"])[0],
        "battery": battery(),
        "public_ip": geo.get("query"),
        "isp": geo.get("isp"),
        "local_ips": local_ips(),
        "wifi": wifi_info(),
        "lat": lat, "lon": lon, "accuracy": acc, "source": src,
        "city": geo.get("city"), "region": geo.get("regionName"), "country": geo.get("country"),
    }


def render_telegram(rec, delayed=False):
    trg = TRIGGER_LABEL.get(rec.get("trigger"), rec.get("trigger", "?"))
    lines = []
    if delayed:
        lines.append("⏳ <b>(atrasado — sem rede na hora)</b>")
    lines += [f"🖥️ <b>{rec.get('hostname')}</b> — <b>{trg}</b>",
              f"🕒 {rec.get('ts_human')}",
              f"👤 {rec.get('user')}",
              f"🔋 bateria: {rec.get('battery')}%", ""]
    lines.append(f"🌐 IP público: <code>{rec.get('public_ip') or '?'}</code>  ({rec.get('isp') or '?'})")
    lines.append(f"🏠 IP local: <code>{(rec.get('local_ips') or '').replace(chr(10), ' | ')}</code>")
    lines.append(f"📶 WiFi: <code>{rec.get('wifi') or '?'}</code>")
    lines.append("")
    if rec.get("lat") and rec.get("lon"):
        if rec.get("source") == "wifi":
            src = f"WiFi, ±{rec.get('accuracy')}m"
        else:
            src = "por IP, aproximada"
        lines.append(f"📍 <b>Localização ({src}):</b>")
        lines.append(f"   {rec.get('city') or '?'}/{rec.get('region') or '?'}, {rec.get('country') or '?'}")
        lines.append(f"   https://maps.google.com/?q={rec['lat']},{rec['lon']}")
    else:
        lines.append("📍 Localização: indisponível")
    return "\n".join(lines)


# ---------------- telegram ----------------
def tg_get(url):
    try:
        with urllib.request.urlopen(url, timeout=65) as r:
            return json.loads(r.read().decode())
    except Exception:
        return {}


def tg_send(text):
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text,
                                   "parse_mode": "HTML"}).encode()
    try:
        r = urllib.request.urlopen(f"{API}/sendMessage", data=data, timeout=20)
        return json.loads(r.read().decode()).get("ok", False)
    except Exception:
        return False


def shq(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def tg_send_photo(path, caption):
    cap = caption[:1000]
    out = sh(f"curl -s --max-time 40 -X POST '{API}/sendPhoto' "
             f"-F chat_id={CHAT_ID} -F parse_mode=HTML "
             f"-F caption={shq(cap)} -F photo=@{shq(path)}", timeout=45)
    return '"ok":true' in out


def post_to_server(rec, photo=None):
    """POSTa o registro pro servidor (Postgres). Devolve True se ok. No-op se não configurado."""
    if not SERVER_INGEST_URL:
        return False
    try:
        # UA custom: o Cloudflare bloqueia o "Python-urllib" padrão (403 Bot Fight)
        headers = {"Content-Type": "application/json", "User-Agent": "LocateMyPC/1.0"}
        if SERVER_INGEST_TOKEN:
            headers["Authorization"] = f"Bearer {SERVER_INGEST_TOKEN}"
        payload = {k: v for k, v in rec.items() if not k.startswith("_")}  # tira flags internas
        if photo and os.path.exists(photo):  # foto da webcam vira base64 -> histórico
            try:
                with open(photo, "rb") as f:
                    payload["photo_b64"] = base64.b64encode(f.read()).decode()
            except Exception:
                pass
        req = urllib.request.Request(SERVER_INGEST_URL, data=json.dumps(payload).encode(), headers=headers)
        urllib.request.urlopen(req, timeout=30).read()
        return True
    except Exception:
        return False


# ---------------- envio + fila ----------------
def send_telegram(rec, photo, delayed=False):
    """Entrega no Telegram (foto ou texto). Devolve bool. (Servidor é tratado à parte.)"""
    text = render_telegram(rec, delayed=delayed)
    if photo and os.path.exists(photo):
        return tg_send_photo(photo, text)
    return tg_send(text)


def enqueue(rec, photo):
    """Guarda o report na fila local (record.json + foto)."""
    try:
        os.makedirs(QUEUE_DIR, exist_ok=True)
        items = sorted(os.listdir(QUEUE_DIR))
        while len(items) >= QUEUE_MAX:
            shutil.rmtree(os.path.join(QUEUE_DIR, items.pop(0)), ignore_errors=True)
        d = os.path.join(QUEUE_DIR, datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "record.json"), "w") as f:
            json.dump(rec, f)
        if photo and os.path.exists(photo):
            shutil.move(photo, os.path.join(d, "photo.jpg"))
    except Exception:
        pass


def flush_queue():
    """Envia todos os pendentes (mais antigos primeiro); para no 1º que falhar."""
    if not os.path.isdir(QUEUE_DIR):
        return
    for name in sorted(os.listdir(QUEUE_DIR)):
        d = os.path.join(QUEUE_DIR, name)
        rp = os.path.join(d, "record.json")
        if not os.path.isfile(rp):
            shutil.rmtree(d, ignore_errors=True)
            continue
        try:
            rec = json.load(open(rp))
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            continue
        photo = os.path.join(d, "photo.jpg")
        photo = photo if os.path.exists(photo) else None
        # servidor primeiro (se ainda não recebeu), depois Telegram
        if not rec.get("_server_done") and post_to_server(rec, photo):
            rec["_server_done"] = True
            try:
                json.dump(rec, open(rp, "w"))
            except Exception:
                pass
        # LOG (keepalive) não vai pro Telegram: sai da fila assim que o servidor confirmar
        if rec.get("trigger") == "log":
            if rec.get("_server_done"):
                shutil.rmtree(d, ignore_errors=True)
            else:
                break  # servidor ainda offline — tenta no próximo ciclo
            continue
        if send_telegram(rec, photo, delayed=True):
            shutil.rmtree(d, ignore_errors=True)
        else:
            break  # ainda offline — tenta no próximo ciclo


def do_report(trigger, with_photo=True):
    rec = collect(trigger)
    photo = take_photo() if with_photo else None
    server_ok = post_to_server(rec, photo)   # servidor SEMPRE (independe do Telegram)
    if trigger == "log":                     # LOG (keepalive): só trilha no servidor, NÃO notifica no Telegram
        if not server_ok:                    # offline -> guarda só p/ o servidor pegar depois
            rec["_server_done"] = False
            enqueue(rec, photo)
        elif photo and os.path.exists(photo):
            try:
                os.remove(photo)
            except OSError:
                pass
        return
    if send_telegram(rec, photo):
        if photo and os.path.exists(photo):
            try:
                os.remove(photo)
            except OSError:
                pass
    else:
        rec["_server_done"] = server_ok      # se servidor já pegou, flush não re-posta
        enqueue(rec, photo)                  # sem Telegram -> guarda p/ reenviar


# ---------------- ações na sessão do usuário (root -> sessão gráfica) ----------------
def gui_target():
    """(user, uid, runtime_dir, wayland_display) da sessão gráfica ativa, ou None."""
    for sid in sh("loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'").split():
        typ = sh(f"loginctl show-session {sid} -p Type --value 2>/dev/null")
        act = sh(f"loginctl show-session {sid} -p Active --value 2>/dev/null")
        if typ in ("wayland", "x11") and act == "yes":
            uid = sh(f"loginctl show-session {sid} -p User --value 2>/dev/null")
            user = sh(f"loginctl show-session {sid} -p Name --value 2>/dev/null")
            rt = f"/run/user/{uid}"
            wl = sh(f"ls {rt} 2>/dev/null | grep -m1 '^wayland-[0-9]'") or "wayland-0"
            return user, uid, rt, wl
    return None


def run_as_user(cmd, gui=False, timeout=25):
    """Roda um comando na sessão do usuário logado (áudio/tela precisam disso). None se não há sessão."""
    t = gui_target()
    if not t:
        return None
    user, uid, rt, wl = t
    env = f"XDG_RUNTIME_DIR={rt} DBUS_SESSION_BUS_ADDRESS=unix:path={rt}/bus"
    if gui:
        env += f" WAYLAND_DISPLAY={wl} DISPLAY=:0"
    return sh(f"sudo -u {user} env {env} {cmd}", timeout=timeout)


# ---------------- comandos ----------------
def handle_command(cmd):
    cmd = cmd.lower().lstrip("/").split("@")[0].strip()
    if cmd in ("locate", "find", "encontrar"):
        do_report("locate", with_photo=True)
    elif cmd == "photo":
        p = take_photo()
        if p:
            tg_send_photo(p, f"📷 {LABEL} — {datetime.now():%d/%m %H:%M:%S}")
            os.remove(p)
        else:
            tg_send("📷 webcam indisponível.")
    elif cmd in ("ip", "net", "rede"):
        geo = public_ip_geo()
        lat, lon = geo.get("lat"), geo.get("lon")
        parts = [
            f"🌐 público: <code>{geo.get('query', '?')}</code> ({geo.get('isp', '?')})",
            f"🏠 local: <code>{local_ips()}</code>",
            f"📶 WiFi: <code>{wifi_info()}</code>",
            f"📍 {geo.get('city', '?')}/{geo.get('regionName', '?')}, {geo.get('country', '?')}",
        ]
        if lat and lon:
            parts.append(f"   https://maps.google.com/?q={lat},{lon}")
        tg_send("\n".join(parts))
    elif cmd in ("lock", "trancar"):
        r = sh("loginctl lock-sessions 2>&1")
        tg_send("🔒 tela bloqueada." if not r else f"🔒 comando enviado ({r[:80]})")
    elif cmd in ("alarm", "alarme"):
        if not gui_target():
            tg_send("🔊 sem sessão gráfica ativa p/ tocar som.")
            return
        run_as_user("pactl set-sink-volume @DEFAULT_SINK@ 100%", gui=False, timeout=8)
        snd = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"
        if not os.path.exists(snd):
            snd = "/usr/share/sounds/freedesktop/stereo/bell.oga"
        # loop em background (não trava) com marcador p/ o /stop achar e matar
        run_as_user(f"sh -c ': LMP_ALARM_LOOP; (for i in $(seq 1 40); do paplay {snd} 2>/dev/null || pw-play {snd} 2>/dev/null || break; done) &'",
                    gui=False, timeout=8)
        tg_send("🔊 alarme tocando — mande <b>/stop</b> pra parar.")
    elif cmd in ("stop", "stopalarm", "alarmstop", "alarm-stop", "alarm_stop", "parar", "silence"):
        run_as_user("sh -c 'pkill -f LMP_ALARM_LOOP; pkill -x paplay; pkill -x pw-play; true'", gui=False, timeout=8)
        tg_send("🔇 alarme parado.")
    elif cmd in ("message", "msg", "aviso"):
        m = os.environ.get("ALERT_MESSAGE", "Este notebook foi perdido/furtado. Contato: gianotto@gmail.com")
        # zenity = diálogo visível; sem sh -c aninhado (as aspas do shq conflitavam) — só & no fim
        run_as_user(f"zenity --warning --title=AVISO --width=520 --text={shq(m)} >/dev/null 2>&1 &", gui=True, timeout=8)
        run_as_user(f"notify-send -u critical -t 0 {shq('⚠️ AVISO')} {shq(m)}", gui=True, timeout=8)
        tg_send("💬 aviso exibido na tela.")
    elif cmd in ("screenshot", "screen", "tela"):
        if not gui_target():
            tg_send("🖼️ sem sessão gráfica ativa.")
            return
        out = f"/tmp/lmp-screen-{int(time.time())}.png"
        # grim (wlroots) / scrot (X11) — no GNOME/Wayland a captura é BLOQUEADA por segurança
        run_as_user(f"sh -c 'grim {out} 2>/dev/null || scrot {out} 2>/dev/null'", gui=True, timeout=20)
        if os.path.exists(out) and os.path.getsize(out) > 1000:
            tg_send_photo(out, f"🖼️ tela — {datetime.now():%d/%m %H:%M:%S}")
            os.remove(out)
        else:
            tg_send("🖼️ captura de tela <b>bloqueada no GNOME/Wayland</b> (restrição de segurança do compositor). Use <b>/photo</b> (webcam) pra ver quem está no note.")
    elif cmd == "status":
        up = sh("uptime -p")
        q = len(os.listdir(QUEUE_DIR)) if os.path.isdir(QUEUE_DIR) else 0
        smin = SAMPLE_INTERVAL // 60
        tg_send(f"🖥️ <b>{LABEL}</b>\n{up}\n👤 {logged_users()}\n🔋 {battery()}%\n"
                f"📥 fila offline: {q}\n🛰️ amostragem: {smin}min" + (" (off)" if not smin else "")
                + (f"\n🔌 servidor: {'on' if SERVER_INGEST_URL else 'off'}"))
    elif cmd in ("help", "start", "ajuda"):
        tg_send("<b>📍 Rastreio:</b>\n/locate — relatório + foto\n/photo — foto webcam\n"
                "/ip (ou /net) — rede + localização\n/status — status\n"
                "\n<b>🚨 Recuperação:</b>\n/lock — bloqueia a tela\n/alarm — toca alarme (/stop pra parar)\n"
                "/message — mostra aviso na tela\n/screenshot — captura a tela (X11/wlroots)\n\n/help — esta ajuda")


def poll_loop():
    offset = None
    res = tg_get(f"{API}/getUpdates?offset=-1").get("result", [])
    if res:
        offset = res[-1]["update_id"] + 1
    last_sample = time.time()
    while True:
        # amostragem periódica de posição (sem foto) — dá o trajeto; bufferiza se offline
        if SAMPLE_INTERVAL and time.time() - last_sample >= SAMPLE_INTERVAL:
            try:
                do_report("log", with_photo=False)
            except Exception:
                pass
            last_sample = time.time()
        url = f"{API}/getUpdates?timeout=50"
        if offset is not None:
            url += f"&offset={offset}"
        data = tg_get(url)
        if not data:
            time.sleep(5)
            continue
        flush_queue()  # rede OK -> envia o que ficou preso offline
        for upd in data.get("result", []):
            offset = upd["update_id"] + 1
            msg = upd.get("message") or upd.get("channel_post") or {}
            chat = str(msg.get("chat", {}).get("id", ""))
            text = (msg.get("text") or "").strip()
            if chat != CHAT_ID:
                continue  # só o dono comanda
            if text.startswith("/"):
                try:
                    handle_command(text)
                except Exception as e:
                    tg_send(f"⚠️ erro no comando: {e}")


def main():
    try:
        do_report("boot", with_photo=True)  # se offline, entra na fila e sai ao reconectar
    except Exception:
        pass
    while True:
        try:
            poll_loop()
        except Exception:
            time.sleep(10)


if __name__ == "__main__":
    main()
