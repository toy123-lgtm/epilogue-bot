#!/usr/bin/env bash
# 30분마다 실행(epilogue-audit-watch.timer): 누가 디스코드 서버 설정을 바꿨는지 로그 채널에 남김.
# 연속 3번 실패하면 ALERT_WEBHOOK 으로 한 번 알리고, 회복되면 한 번 알림. (예전엔 꺼진 걸 아무도 몰랐음)
set -uo pipefail
D=${EPILOGUE_DATA_DIR:-/var/lib/epilogue-bot}
cd "$(dirname "$0")/.."
URL=$(printf '%s' "${ALERT_WEBHOOK:-}" | tr -d '[:space:]"'"'")
notify() { echo "$1"; [ -n "$URL" ] || return 0
  curl -fsS -m 20 -H 'Content-Type: application/json' -A epilogue-ops \
    -d "{\"content\":\"$1\",\"allowed_mentions\":{\"parse\":[]}}" "$URL" >/dev/null 2>&1 || echo "웹훅 전송 실패"; }
fails=$(cat "$D/audit_watch_fails" 2>/dev/null || echo 0)
if ${AUDIT_WATCH_CMD:-python3 epilogue_audit_watch.py epilogue_config.json}; then
  date +%s > "$D/audit_watch_ok"; echo 0 > "$D/audit_watch_fails"
  [ "$fails" -lt 3 ] || notify "✅ 에필로그 서버 설정 감시가 다시 정상이에요"
else
  fails=$((fails + 1)); echo "$fails" > "$D/audit_watch_fails"
  [ "$fails" -ne 3 ] || notify "⚠️ 에필로그 서버 설정 감시가 계속 실패하고 있어요. journalctl -u epilogue-audit-watch 확인 필요"
fi
exit 0
