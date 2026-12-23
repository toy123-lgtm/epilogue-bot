#!/usr/bin/env bash
# 하루 1번(epilogue-backup.timer, 매일 04:10): 기록 파일을 /var/lib/epilogue-bot/backups 에 날짜별로 복사하고 14일치만 보관.
#  - 복사본이 올바른 JSON인지 확인한 뒤에만 남김 (깨진 복사본은 버림)
#  - 서버가 통째로 사라지는 경우 대비: state.json(입장·분배 기록)을 BACKUP_WEBHOOK 채널에 파일로 올림.
#    BACKUP_WEBHOOK 이 없으면 ALERT_WEBHOOK 채널. 어느 쪽이든 운영진만 보는 채널로 확인될 때만 보냄.
#    대숲 작성자 기록(confess_state.json)은 익명 보호를 위해 서버 밖으로 보내지 않음.
#  - 백업이나 서버 밖 전송이 실패하면 ALERT_WEBHOOK(고장 알림 채널)으로 알림
# 복구는 deploy/restore.sh 참고.
set -uo pipefail
D=${EPILOGUE_DATA_DIR:-/var/lib/epilogue-bot}; B="$D/backups"; mkdir -p "$B"; chmod 700 "$B"
day=$(date +%F)
clean() { printf '%s' "${1:-}" | tr -d '[:space:]"'"'"; }
ALERT=$(clean "${ALERT_WEBHOOK:-}"); URL=$(clean "${BACKUP_WEBHOOK:-}")
alert() { echo "$1"; [ -n "$ALERT" ] || return 0
  curl -fsS -m 20 -H 'Content-Type: application/json' -A epilogue-ops \
    -d "{\"content\":\"$1\",\"allowed_mentions\":{\"parse\":[]}}" "$ALERT" >/dev/null 2>&1 || echo "고장 알림 전송 실패"; }
valid() { python3 -I -c 'import json,sys; json.load(open(sys.argv[1],encoding="utf-8"))' "$1" 2>/dev/null; }

bad=""
for f in state.json confess_state.json usage_log.json; do
  [ -f "$D/$f" ] || continue
  out="$B/${f%.json}-$day.json"; tmp="$out.tmp"; ok=""
  for try in 1 2 3; do  # 봇이 막 저장하는 순간이면 잠깐 뒤 다시
    # cp -p 를 쓰지 않음: 원본 수정 시각을 따라가면 오래 안 바뀐 파일의 백업이 14일 정리에 바로 지워짐
    cp "$D/$f" "$tmp" && chmod 600 "$tmp" && valid "$tmp" && { mv -f "$tmp" "$out"; ok=1; break; }
    sleep "${BACKUP_RETRY_SEC:-5}"
  done
  rm -f "$tmp"
  [ -n "$ok" ] || bad="$bad $f"
done
find "$B" -name '*.json' -mtime +14 -delete
[ -f "$B/state-$day.json" ] && date +%s > "$D/backup_last_ok"
echo "백업 완료: $(ls "$B" | wc -l)개 보관"
[ -z "$bad" ] || alert "⚠️ 에필로그 봇 기록 백업 실패:$bad (서버 기록 파일이 깨졌을 수 있어요. bash ~/epilogue-bot/deploy/restore.sh list 로 확인)"

URL=${URL:-$ALERT}  # 따로 지정이 없으면 고장 알림 채널
if [ -n "$URL" ]; then  # 어느 채널이든 보낼 때마다 운영진 전용인지 확인. 권한이 풀리면 그날부터 안 보냄
  if CHECK_WEBHOOK="$URL" ${PRIVATE_CHECK_CMD:-python3 -I "$(dirname "$0")/channel_is_private.py"}; then
    rm -f "$D/backup_refused"
  else
    URL=""
    [ -f "$D/backup_refused" ] || alert "⚠️ 에필로그 봇 기록을 서버 밖에 백업하지 않았어요. 백업 채널을 운영진만 볼 수 있는지 확인되지 않았어요"
    : > "$D/backup_refused"
  fi
fi

if [ -z "$URL" ]; then
  echo "서버 밖 사본 꺼짐 (보낼 곳 없음)"
elif [ -f "$B/state-$day.json" ]; then
  # 옛 state.json 에는 대숲 기록(작성자 ID)이 남아 있을 수 있어, 밖으로 보내는 사본에서는 반드시 뺌. 실패하면 안 보냄
  send="$B/.offsite-$day.tmp"; name="state-$day.json"
  if ! (umask 077; python3 -I -c 'import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8")); d.pop("confess",None)
json.dump(d,open(sys.argv[2],"w",encoding="utf-8"),ensure_ascii=False)' "$B/state-$day.json" "$send"); then
    rm -f "$send"; alert "⚠️ 백업 사본을 만들지 못해 보내지 않았어요 ($day)"; exit 0
  fi
  if [ "$(stat -c %s "$send")" -gt 8000000 ]; then  # 디스코드 첨부 한도(10MB) 대비
    gzip -c "$send" > "$send.gz"; send="$send.gz"; name="$name.gz"
  fi
  watch="아직없음"; [ -f "$D/audit_watch_ok" ] && watch=$(TZ=Asia/Seoul date -d @"$(cat "$D/audit_watch_ok")" '+%m/%d %H:%M')
  if curl -fsS -m 60 -A epilogue-ops -F "payload_json={\"content\":\"🗄️ 에필로그 봇 기록 백업 $day (대숲 기록 제외) · 서버 설정 감시 마지막 성공 $watch\",\"allowed_mentions\":{\"parse\":[]}}" \
      -F "file=@$send;filename=$name" "$URL" >/dev/null 2>&1; then
    date +%s > "$D/backup_offsite_ok"; : > "$D/backup_offsite_v2"; echo "서버 밖 사본 전송 완료"
  else
    alert "⚠️ 에필로그 봇 기록을 백업 채널로 보내지 못했어요 ($day). 웹훅 주소를 확인해 주세요"
  fi
  rm -f "$B/.offsite-$day.tmp" "$B/.offsite-$day.tmp.gz"
fi
exit 0
