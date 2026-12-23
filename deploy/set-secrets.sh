#!/usr/bin/env bash
# 서버에서 실행: 비밀값을 화면에 안 보이게 입력받아 /etc/epilogue-bot.env(root만 읽기)에 저장. 빈칸으로 두면 기존 값 유지.
set -euo pipefail
F=/etc/epilogue-bot.env
get() { sudo grep -m1 "^$1=" "$F" 2>/dev/null | cut -d= -f2- || true; }
ask() { local v; if [ -n "${SHOW:-}" ]; then read -r -p "$2 (건너뛰려면 Enter): " v; else read -r -s -p "$2 (건너뛰려면 Enter): " v; echo >&2; fi; v="${v//[[:space:]]/}"; v="${v#\"}"; v="${v%\"}"; echo "${v:-$(get "$1")}"; }
TOKEN=$(ask DISCORD_TOKEN "디스코드 봇 토큰 붙여넣기")
ALERT=$(ask ALERT_WEBHOOK "고장 알림 웹훅 주소")
SHEET=$(ask SHEET_WEBHOOK "출석 시트 웹 앱 주소")
BACKUP=$(ask BACKUP_WEBHOOK "기록 백업 채널 웹훅 주소")
printf 'DRY_RUN=false\nEPILOGUE_STATE=/var/lib/epilogue-bot/state.json\nDISCORD_TOKEN=%s\nALERT_WEBHOOK=%s\nSHEET_WEBHOOK=%s\nBACKUP_WEBHOOK=%s\n' \
  "$TOKEN" "$ALERT" "$SHEET" "$BACKUP" | sudo tee "$F" >/dev/null
sudo chmod 600 "$F"
[ -n "${SHOW:-}" ] && clear
echo "저장 완료 (토큰 ${#TOKEN}자, 알림 $([ -n "$ALERT" ] && echo 있음 || echo 없음), 시트 $([ -n "$SHEET" ] && echo 있음 || echo 없음), 백업 $([ -n "$BACKUP" ] && echo 있음 || echo 없음))"
