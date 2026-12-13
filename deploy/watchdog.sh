#!/usr/bin/env bash
# 5분마다 실행(epilogue-watchdog.timer): 봇이 꺼졌거나 계속 다시 켜지면 ALERT_WEBHOOK 으로 운영진 채널에 알림.
# 같은 문제는 3시간에 한 번만, 회복되면 한 번 알림. 웹훅 주소는 출력하지 않음.
set -uo pipefail
D=/var/lib/epilogue-bot; mkdir -p "$D"
URL=$(printf '%s' "${ALERT_WEBHOOK:-}" | tr -d '[:space:]"'"'")
notify() { [ -n "$URL" ] || { echo "ALERT_WEBHOOK 없음: $1"; return 0; }
  curl -fsS -m 20 -H 'Content-Type: application/json' -A epilogue-ops \
    -d "{\"content\":\"$1\",\"allowed_mentions\":{\"parse\":[]}}" "$URL" >/dev/null 2>&1 || echo "웹훅 전송 실패"; }
now=$(date +%s)
active=$(systemctl is-active epilogue-bot)
nr=$(systemctl show -p NRestarts --value epilogue-bot)
prev=$(cat "$D/wd_restarts" 2>/dev/null || echo "$nr"); echo "$nr" > "$D/wd_restarts"
bad=""
[ "$active" = active ] || bad="🚨 에필로그 봇이 꺼져 있어요 (상태: $active). 서버에서 sudo systemctl restart epilogue-bot 확인 필요"
if [ -z "$bad" ] && [ "$nr" -ge $((prev + 3)) ]; then bad="⚠️ 에필로그 봇이 최근 5분 사이 $((nr - prev))번 다시 켜졌어요 (토큰·코드 오류 가능). journalctl -u epilogue-bot 확인 필요"; fi
last=$(cat "$D/wd_alert" 2>/dev/null || echo 0)
if [ -n "$bad" ]; then
  if [ $((now - last)) -ge 10800 ]; then notify "$bad"; echo "$now" > "$D/wd_alert"; fi
  echo "$bad"
elif [ "$last" != 0 ]; then
  notify "✅ 에필로그 봇이 다시 정상 동작 중이에요"; echo 0 > "$D/wd_alert"
fi
