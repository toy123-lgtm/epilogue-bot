#!/usr/bin/env bash
# 오라클 우분투 서버에서 1회 실행: bash deploy/setup.sh
# 토큰 등 비밀값은 /etc/epilogue-bot.env (root만 읽기)에 따로 넣음. 저장소에는 절대 넣지 않음.
set -euo pipefail
cd "$(dirname "$0")/.."
sudo apt-get update -y
sudo apt-get install -y python3-venv git fonts-noto-cjk
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
sudo mkdir -p /var/lib/epilogue-bot
sudo chown ubuntu:ubuntu /var/lib/epilogue-bot
[ -f /var/lib/epilogue-bot/state.json ] || echo '{}' > /var/lib/epilogue-bot/state.json
if [ ! -f /etc/epilogue-bot.env ]; then
  sudo install -m 600 -o root -g root /dev/null /etc/epilogue-bot.env
  printf 'DRY_RUN=false\nEPILOGUE_STATE=/var/lib/epilogue-bot/state.json\nDISCORD_TOKEN=\nALERT_WEBHOOK=\nSHEET_WEBHOOK=\nBACKUP_WEBHOOK=\n' \
    | sudo tee /etc/epilogue-bot.env >/dev/null
  echo "→ sudo nano /etc/epilogue-bot.env 로 토큰·웹훅을 넣어 주세요"
fi
sudo cp deploy/epilogue-bot.service /etc/systemd/system/
sudo cp deploy/epilogue-watchdog.service deploy/epilogue-watchdog.timer /etc/systemd/system/
sudo cp deploy/epilogue-backup.service deploy/epilogue-backup.timer /etc/systemd/system/
sudo cp deploy/epilogue-auto-update.service deploy/epilogue-auto-update.timer /etc/systemd/system/
sudo cp deploy/epilogue-audit-watch.service deploy/epilogue-audit-watch.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable epilogue-bot
sudo systemctl enable --now epilogue-watchdog.timer epilogue-backup.timer epilogue-auto-update.timer epilogue-audit-watch.timer
# 서버 밖 사본이 한 번도 안 갔으면 새벽까지 기다리지 않고 바로 한 번
[ -f /var/lib/epilogue-bot/backup_offsite_v2 ] || sudo systemctl start --no-block epilogue-backup || true
echo "완료. 비밀값 입력 후: sudo systemctl restart epilogue-bot && journalctl -u epilogue-bot -f"
