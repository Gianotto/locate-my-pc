"""Locate My PC — ingest dos reports do tracker + página de histórico (mapa)."""
import os
import json
import time
import base64
import threading
from fastapi import FastAPI, Request, HTTPException, Header
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
import psycopg
from psycopg.rows import dict_row

DB = os.environ["DATABASE_URL"]
TOKEN = os.environ.get("INGEST_TOKEN", "").strip()
ALLOWED_EMAIL = os.environ.get("ALLOWED_EMAIL", "").strip().lower()
RETENTION_DAYS = int(os.environ.get("RETENTION_DAYS", "30"))  # 0 = nunca apaga

app = FastAPI(title="Locate My PC")

FIELDS = ["ts", "trigger", "hostname", "user", "battery", "public_ip", "isp",
          "local_ips", "wifi", "lat", "lon", "accuracy", "source", "city", "region", "country"]


def db():
    return psycopg.connect(DB, row_factory=dict_row)


def _ensure_schema():
    """Migração idempotente: a coluna photo pode faltar em bancos antigos (initdb só roda em volume novo)."""
    for _ in range(30):
        try:
            with db() as c, c.cursor() as cur:
                cur.execute("ALTER TABLE tracks ADD COLUMN IF NOT EXISTS photo BYTEA")
            return
        except Exception:
            time.sleep(2)  # espera o Postgres subir


_ensure_schema()


def _retention_loop():
    """Apaga registros mais velhos que RETENTION_DAYS, 1x/dia (privacidade)."""
    while True:
        try:
            with db() as c, c.cursor() as cur:
                cur.execute("DELETE FROM tracks WHERE ts < now() - make_interval(days => %s)",
                            (RETENTION_DAYS,))
        except Exception:
            pass
        time.sleep(24 * 3600)


if RETENTION_DAYS > 0:
    threading.Thread(target=_retention_loop, daemon=True).start()


def guard(request: Request):
    """Defense-in-depth: se ALLOWED_EMAIL setado, exige o header injetado pelo Cloudflare Access."""
    if ALLOWED_EMAIL:
        email = request.headers.get("cf-access-authenticated-user-email", "").strip().lower()
        if email != ALLOWED_EMAIL:
            raise HTTPException(status_code=403, detail="forbidden (Cloudflare Access)")


@app.get("/health", response_class=PlainTextResponse)
def health():
    return "ok"


@app.post("/ingest")
async def ingest(request: Request, authorization: str = Header(default="")):
    if TOKEN and authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="unauthorized")
    rec = await request.json()
    photo_b64 = rec.pop("photo_b64", None)  # tira do raw (não incha o JSONB)
    vals = {k: rec.get(k) for k in FIELDS}
    vals["raw"] = json.dumps(rec)
    try:
        vals["photo"] = base64.b64decode(photo_b64) if photo_b64 else None
    except Exception:
        vals["photo"] = None
    cols = ",".join(f'"{k}"' for k in FIELDS) + ",raw,photo"
    ph = ",".join(f"%({k})s" for k in FIELDS) + ",%(raw)s,%(photo)s"
    with db() as c, c.cursor() as cur:
        cur.execute(f"INSERT INTO tracks ({cols}) VALUES ({ph})", vals)
    return {"ok": True}


@app.get("/api/photo/{track_id}")
def photo(track_id: int, request: Request):
    guard(request)
    with db() as c, c.cursor() as cur:
        cur.execute("SELECT photo FROM tracks WHERE id=%s", (track_id,))
        row = cur.fetchone()
    if not row or not row["photo"]:
        raise HTTPException(status_code=404, detail="sem foto")
    return Response(bytes(row["photo"]), media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/points")
def points(request: Request, limit: int = 20, trigger: str = ""):
    guard(request)
    where = "lat IS NOT NULL"
    params = []
    trg = (trigger or "").strip().lower()
    if trg in ("boot", "locate", "log"):     # whitelist -> nada de SQL do usuário no WHERE
        where += " AND trigger = %s"
        params.append(trg)
    params.append(limit)
    with db() as c, c.cursor() as cur:
        cur.execute(
            'SELECT id, ts, trigger, lat, lon, accuracy, source, city, region, country, '
            'public_ip, isp, wifi, battery, "user", (photo IS NOT NULL) AS has_photo FROM tracks '
            f'WHERE {where} ORDER BY ts DESC LIMIT %s', params)
        rows = cur.fetchall()
    for r in rows:
        r["ts"] = r["ts"].isoformat() if r["ts"] else None
    return JSONResponse(rows)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    guard(request)
    return HTMLResponse(PAGE)


PAGE = """<!doctype html>
<html lang="pt-BR"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Locate My PC</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
 :root{color-scheme:light dark}
 html,body{height:100%}
 *{box-sizing:border-box} body{margin:0;font:14px/1.4 system-ui,sans-serif;display:flex;flex-direction:column}
 header{flex:0 0 auto;padding:10px 16px;background:#111;color:#eee;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
 header b{font-size:16px} .muted{color:#9aa}
 header select,header input{background:#222;color:#eee;border:1px solid #444;border-radius:4px;padding:2px 4px}
 #map{flex:0 0 55vh;width:100%}
 .wrap{flex:1 1 auto;min-height:0;padding:8px 12px;overflow:auto}
 table{border-collapse:collapse;width:100%;font-size:12px}
 th,td{padding:5px 8px;border-bottom:1px solid #8883;text-align:left;white-space:nowrap}
 th{position:sticky;top:0;background:#222;color:#eee}
 tr:hover{background:#8881;cursor:pointer}
 .tag{padding:1px 6px;border-radius:4px;font-size:11px;color:#fff}
 .boot{background:#c0392b}.locate{background:#2980b9}.sample{background:#27ae60}.log{background:#27ae60}
 a{color:#3aa}
</style></head><body>
<header>
 <b>🖥️ Locate My PC</b>
 <span class="muted" id="summary">carregando…</span>
 <span style="margin-left:auto">
  <label>evento <select id="trigger" onchange="load()">
   <option value="">todos</option>
   <option value="boot">BOOT</option>
   <option value="locate">/locate</option>
   <option value="log">LOG</option>
  </select></label>
  <label>limite <input id="limit" type="number" value="20" style="width:70px" onchange="load()"></label>
  <button onclick="load()">recarregar</button></span>
</header>
<div id="map"></div>
<div class="wrap"><table id="tbl"><thead><tr>
 <th>quando</th><th>evento</th><th>foto</th><th>local</th><th>±m</th><th>fonte</th><th>IP público</th><th>ISP</th><th>WiFi</th><th>🔋</th><th>usuário</th><th>mapa</th>
</tr></thead><tbody></tbody></table></div>
<script>
const map = L.map('map').setView([-15,-47], 4);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'© OpenStreetMap'}).addTo(map);
let layer = L.layerGroup().addTo(map);
const fmt = s => s ? new Date(s).toLocaleString('pt-BR') : '?';
const tagClass = t => ({boot:'boot',locate:'locate',log:'log',sample:'sample'}[t] || 'log');

async function load(){
  const lim = document.getElementById('limit').value || 20;
  const trg = document.getElementById('trigger').value;
  const url = '/api/points?limit='+lim+(trg?'&trigger='+encodeURIComponent(trg):'');
  const rows = await (await fetch(url)).json();
  layer.clearLayers();
  const tb = document.querySelector('#tbl tbody'); tb.innerHTML='';
  const pts = [];
  // rows vem desc (recente primeiro); trilha em ordem crescente de tempo
  const asc = [...rows].reverse();
  asc.forEach(r=>{
    const ll=[r.lat,r.lon]; pts.push(ll);
    const acc = r.accuracy||0;
    const color = r.trigger==='boot'?'#c0392b':(r.trigger==='locate'?'#2980b9':'#27ae60');
    if(acc>0) L.circle(ll,{radius:acc,color,weight:1,fillOpacity:.08}).addTo(layer);
    const thumb = r.has_photo ? `<br><a href="/api/photo/${r.id}" target="_blank"><img src="/api/photo/${r.id}" style="max-width:220px;margin-top:6px;border-radius:4px"></a>` : '';
    L.circleMarker(ll,{radius:5,color,fillColor:color,fillOpacity:.9}).addTo(layer)
      .bindPopup(`<b>${r.trigger}</b><br>${fmt(r.ts)}<br>${r.city||'?'}/${r.region||'?'}<br>±${acc}m (${r.source})<br>${r.public_ip||''} ${r.isp||''}${thumb}`);
  });
  if(pts.length){ L.polyline(pts,{color:'#888',weight:2,opacity:.6,dashArray:'4'}).addTo(layer);
                  map.fitBounds(pts,{padding:[30,30]}); }
  document.getElementById('summary').textContent = rows.length+' pontos · último: '+(rows[0]?fmt(rows[0].ts):'—');
  rows.forEach(r=>{
    const tr=document.createElement('tr');
    const th = r.has_photo?`<a href="/api/photo/${r.id}" target="_blank"><img src="/api/photo/${r.id}" style="height:34px;border-radius:3px;vertical-align:middle"></a>`:'';
    tr.innerHTML=`<td>${fmt(r.ts)}</td><td><span class="tag ${tagClass(r.trigger)}">${r.trigger}</span></td><td>${th}</td>
      <td>${r.city||'?'}/${r.region||'?'}, ${r.country||'?'}</td><td>${r.accuracy||''}</td><td>${r.source||''}</td>
      <td>${r.public_ip||''}</td><td>${r.isp||''}</td><td>${r.wifi||''}</td><td>${r.battery||''}</td><td>${r.user||''}</td>
      <td><a href="https://maps.google.com/?q=${r.lat},${r.lon}" target="_blank">📍</a></td>`;
    tr.onclick=()=>{map.setView([r.lat,r.lon],16);};
    tb.appendChild(tr);
  });
}
load();
</script></body></html>"""
