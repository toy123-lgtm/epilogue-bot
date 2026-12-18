#!/usr/bin/env bash
# 하루 1번(epilogue-backup.timer): 기록 파일을 /var/lib/epilogue-bot/backups 에 날짜별로 복사하고 14일치만 보관.
# 서버가 통째로 사라지는 경우까지 대비하려면 /etc/epilogue-bot.env 에 BACKUP_WEBHOOK(운영진만 보는 비공개 채널 웹훅)을 넣으세요.
#  → state.json 만 파일로 올려 줍니다. 대숲 작성자 기록(confess_state.json)은 익명 보호를 위해 서버 밖으로 보내지 않습니다.
set -uo pipefail
D=/var/lib/epilogue-bot; B="$D/backups"; mkdir -p "$B"; chmod 700 "$B"
day=$(date +%F)
for f in state.json confess_state.json; do
  [ -f "$D/$f" ] && cp -p "$D/$f" "$B/${f%.json}-$day.json"
done
find "$B" -name '*.json' -mtime +14 -delete
echo "백업 완료: $(ls "$B" | wc -l)개 보관"
URL=$(printf '%s' "${BACKUP_WEBHOOK:-}" | tr -d '[:space:]"'"'")
if [ -n "$URL" ] && [ -f "$B/state-$day.json" ]; then
  curl -fsS -m 60 -A epilogue-ops -F "payload_json={\"content\":\"🗄️ 에필로그 봇 기록 백업 $day\",\"allowed_mentions\":{\"parse\":[]}}" \
    -F "file=@$B/state-$day.json;filename=state-$day.json" "$URL" >/dev/null 2>&1 && echo "서버 밖 사본 전송 완료" || echo "서버 밖 사본 전송 실패"
fi
