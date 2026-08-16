#!/usr/bin/env python3
# Diagnóstico da geolocalização por WiFi (Google Geolocation API).
# Rode:  sudo python3 test-geo.sh     (precisa root p/ ler o tracker.env)
# Mostra a resposta CRUA da Google em algumas configs — não imprime a chave.
import subprocess, json, urllib.request, urllib.error, re, sys

ENV = "/etc/locate-my-pc/tracker.env"
key = ""
try:
    for line in open(ENV):
        m = re.match(r"\s*GOOGLE_GEOLOCATION_KEY\s*=\s*(.+)", line)
        if m:
            key = m.group(1).strip().strip('"').strip("'")
except PermissionError:
    print("Precisa de sudo p/ ler", ENV); sys.exit(1)
if not key:
    print("GOOGLE_GEOLOCATION_KEY vazio no", ENV); sys.exit(1)

scan = subprocess.run("nmcli -t -f BSSID,SIGNAL dev wifi list",
                      shell=True, capture_output=True, text=True).stdout
aps = []
for line in scan.splitlines():
    p = line.rsplit(":", 1)
    if len(p) == 2:
        try:
            s = int(p[1])
        except ValueError:
            continue
        aps.append((s, {"macAddress": p[0].replace("\\:", ":"),
                        "signalStrength": int(s / 2 - 100)}))
aps.sort(key=lambda x: x[0], reverse=True)
print(f"APs vistos: {len(aps)}  (mais fortes primeiro)")
for s, a in aps[:5]:
    print(f"  {a['macAddress']}  {a['signalStrength']} dBm")


def query(consider_ip, n):
    top = [a[1] for a in aps[:n]]
    body = json.dumps({"considerIp": consider_ip, "wifiAccessPoints": top}).encode()
    req = urllib.request.Request(
        f"https://www.googleapis.com/geolocation/v1/geolocate?key={key}",
        data=body, headers={"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=15).read().decode()
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}: {e.read().decode()}"
    except Exception as e:
        return f"ERR: {e}"


for ci, n in [(False, 15), (True, 15), (False, 50)]:
    print(f"\n--- considerIp={ci}, top {n} APs ---")
    print(query(ci, n))
