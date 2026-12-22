#!/usr/bin/env bash
# 5분마다 실행(epilogue-auto-update.timer, root): main에 새 커밋이 있으면 update.sh로 반영.
# 반영 뒤 봇이 안 살아나면 직전 커밋으로 되돌리고 ALERT_WEBHOOK 으로 알림. 실패한 커밋은 같은 걸로 다시 시도하지 않음.
# 끄기: sudo touch /var/lib/epilogue-bot/auto_update_off  (켜기: 그 파일 삭제)
set -uo pipefail
R=/home/ubuntu/epilogue-bot; D=/var/lib/epilogue-bot; mkdir -p "$D"
[ -e "$D/auto_update_off" ] && { echo "자동 반영 꺼짐"; exit 0; }
exec 9>"$D/auto_update.lock"; flock -n 9 || { echo "다른 반영 진행 중"; exit 0; }
URL=$(printf '%s' "${ALERT_WEBHOOK:-}" | tr -d '[:space:]"'"'")
notify() { [ -n "$URL" ] || { echo "ALERT_WEBHOOK 없음: $1"; return 0; }
  curl -fsS -m 20 -H 'Content-Type: application/json' -A epilogue-ops \
    -d "{\"content\":\"$1\",\"allowed_mentions\":{\"parse\":[]}}" "$URL" >/dev/null 2>&1 || echo "웹훅 전송 실패"; }
g() { sudo -u ubuntu git -C "$R" "$@"; }
g fetch -q origin main || { echo "fetch 실패"; exit 0; }
cur=$(g rev-parse HEAD); new=$(g rev-parse origin/main)
[ "$cur" = "$new" ] && exit 0
[ "$(cat "$D/au_bad" 2>/dev/null)" = "$new" ] && { echo "실패했던 커밋($new)이라 건너뜀"; exit 0; }
# 서버에서 직접 고친 파일이 있으면(pull 충돌 가능) 건드리지 않고 알림
if ! g merge-base --is-ancestor "$cur" "$new"; then notify "⚠️ 자동 반영 중단: 서버 코드가 main과 갈라졌어요. 서버에서 확인 필요"; echo "$new" > "$D/au_bad"; exit 0; fi
nr0=$(systemctl show -p NRestarts --value epilogue-bot)
subj=$(g log -1 --format=%s "$new" | cut -c1-80)
echo "반영 시작: $cur -> $new ($subj)"
sudo -u ubuntu bash "$R/deploy/update.sh" || true   # 내부에서 git pull, 설치 갱신, 재시작(~20초 대기)
sleep 40
ok=1
[ "$(g rev-parse HEAD)" = "$new" ] || ok=0
[ "$(systemctl is-active epilogue-bot)" = active ] || ok=0
nr1=$(systemctl show -p NRestarts --value epilogue-bot)
[ $((nr1 - nr0)) -le 1 ] || ok=0
if [ "$ok" = 1 ]; then notify "✅ 에필로그 봇 자동 반영 완료: $subj (${new:0:7})"; exit 0; fi
echo "반영 실패 → 되돌림: $cur"
echo "$new" > "$D/au_bad"
g reset -q --hard "$cur"
sudo -u ubuntu bash "$R/deploy/setup.sh" >/tmp/epilogue-setup.log 2>&1 || true
systemctl restart epilogue-bot; sleep 20
st=$(systemctl is-active epilogue-bot)
notify "🚨 에필로그 봇 자동 반영 실패: ${new:0:7} ($subj). 직전 버전 ${cur:0:7} 으로 되돌렸고 지금 봇 상태: $st. journalctl -u epilogue-bot 확인 필요"
