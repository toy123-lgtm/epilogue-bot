#!/usr/bin/env bash
# 서버에서 실행: 최신 코드 받기 → 설치 갱신 → (처음 1번) 공지·버튼판·일정표 게시 → 재시작 → 점검 결과 출력
# Cloud Shell에서 한 줄:  ssh -i ~/.ssh/epilogue ubuntu@$(cat ~/epilogue-ip) 'bash ~/epilogue-bot/deploy/update.sh'
set -uo pipefail
cd /home/ubuntu/epilogue-bot
git checkout -q -- epilogue_state.json 2>/dev/null || true  # 저장소에서 빠진 옛 기록 파일 때문에 pull이 막히지 않게
git pull -q origin main && echo "✅ 코드: $(git log --oneline -1)"
bash deploy/setup.sh >/tmp/epilogue-setup.log 2>&1 && echo "✅ 설치 갱신 완료" || { echo "❌ 설치 실패:"; tail -5 /tmp/epilogue-setup.log; }
sudo systemctl stop epilogue-bot
sudo bash -c 'set -a; . /etc/epilogue-bot.env; set +a; cd /home/ubuntu/epilogue-bot && .venv/bin/python -I deploy/raid_intro.py auto' 2>&1 | grep -v "^\[" | tail -5
sudo chown ubuntu:ubuntu /var/lib/epilogue-bot/state.json
sudo systemctl start epilogue-bot
sleep 20
echo "---- 점검 ----"
echo "서비스: $(systemctl is-active epilogue-bot) (켜진 시각 $(systemctl show -p ActiveEnterTimestamp --value epilogue-bot))"
echo "감시 타이머: $(systemctl is-active epilogue-watchdog.timer)"
bk() { [ -f "/var/lib/epilogue-bot/$1" ] && date -d @"$(cat "/var/lib/epilogue-bot/$1")" '+%F %H:%M' || echo "$2"; }
echo "백업: 타이머 $(systemctl is-active epilogue-backup.timer), 마지막 서버 안 백업 $(bk backup_last_ok 아직없음), 서버 밖 사본 $(sudo grep -qE '^BACKUP_WEBHOOK=.+' /etc/epilogue-bot.env && echo "켜짐(마지막 $(bk backup_offsite_ok 아직없음))" || echo '꺼짐 ← BACKUP_WEBHOOK 필요')"
echo "서버 설정 감시: 타이머 $(systemctl is-active epilogue-audit-watch.timer), 마지막 성공 $(bk audit_watch_ok 아직없음)"
echo "재시작 횟수: $(systemctl show -p NRestarts --value epilogue-bot)"
echo "메모리 여유: $(free -m | awk '/Mem/{print $7}')MB, 디스크 여유: $(df -h / | awk 'NR==2{print $4}')"
echo "최근 오류(24시간): $(journalctl -u epilogue-bot --since '24 hours ago' --no-pager | grep -ciE 'error|traceback|실패')건"
journalctl -u epilogue-bot --no-pager -n 8 | grep -v 'voice will' | cut -c17-170
