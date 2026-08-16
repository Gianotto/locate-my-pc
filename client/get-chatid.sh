#!/usr/bin/env bash
# Descobre seu chat_id do Telegram SEM expor o token (lido via read -s).
# Uso:  ./get-chatid.sh
set -uo pipefail
read -rsp "Cole o token do bot (@BotFather): " TOKEN; echo
[ -z "${TOKEN:-}" ] && { echo "token vazio."; exit 1; }
echo ">> Agora MANDE qualquer mensagem para o seu bot no Telegram."
read -rp ">> Feito? tecle ENTER para buscar o chat_id... " _
curl -s "https://api.telegram.org/bot${TOKEN}/getUpdates" | python3 -c '
import sys, json
d = json.load(sys.stdin)
if not d.get("ok"):
    print("Erro da API:", d.get("description", "resposta inválida")); sys.exit(1)
res = d.get("result", [])
if not res:
    print("Nenhuma mensagem recebida ainda. Mande uma msg pro bot e rode de novo."); sys.exit(1)
seen = set()
for u in res:
    m = u.get("message") or u.get("channel_post") or {}
    c = m.get("chat", {})
    cid = c.get("id")
    if cid and cid not in seen:
        seen.add(cid)
        who = c.get("username") or c.get("first_name") or c.get("title") or "?"
        ctype = c.get("type", "?")
        print(f"  chat_id: {cid}   ({ctype}: {who})")
print("\n>> Use o chat_id acima em TELEGRAM_CHAT_ID no tracker.env")
'
