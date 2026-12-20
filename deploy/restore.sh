#!/usr/bin/env bash
# 봇 기록 복구. Cloud Shell에서 (서버 주소는 update.sh 와 같음):
#   목록 보기       ssh -i ~/.ssh/epilogue ubuntu@$(cat ~/epilogue-ip) 'bash ~/epilogue-bot/deploy/restore.sh list'
#   날짜로 되돌리기  ... 'bash ~/epilogue-bot/deploy/restore.sh 2026-12-19'        (그날 백업 3개 모두)
#   하나만          ... 'bash ~/epilogue-bot/deploy/restore.sh 2026-12-19 state'  (state | confess | usage)
#   파일로 되돌리기  ... 'bash ~/epilogue-bot/deploy/restore.sh ~/state-2026-12-19.json'
#                   (새 서버라 백업 폴더가 없을 때: 백업 채널에서 받은 파일을 scp 로 올린 뒤. .json.gz 도 됨)
# 순서: 고를 파일이 올바른지 확인 → 봇 끄기 → 지금 기록을 backups/before-restore-시각-* 로 보관 → 덮어쓰기 → 봇 켜기 → 상태 출력
set -uo pipefail
D=${EPILOGUE_DATA_DIR:-/var/lib/epilogue-bot}; B="$D/backups"
SVC=${EPILOGUE_SVC_CMD:-sudo systemctl}
valid() { python3 -I -c 'import json,sys; json.load(open(sys.argv[1],encoding="utf-8"))' "$1" 2>/dev/null; }
die() { echo "❌ $1"; exit 1; }

case "${1:-}" in
  ""|-h|--help) sed -n 2,8p "$0"; exit 0 ;;
  list)
    echo "---- 지금 기록 ----"
    for f in state.json confess_state.json usage_log.json; do
      [ -f "$D/$f" ] || { echo "$f: 없음"; continue; }
      valid "$D/$f" && s="정상" || s="깨짐"
      echo "$f: $s, $(stat -c %s "$D/$f")바이트, 수정 $(date -d @"$(stat -c %Y "$D/$f")" '+%F %H:%M')"
    done
    echo "---- 백업 (날짜별) ----"
    ls "$B" 2>/dev/null | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' | sort -u | while read -r d; do
      echo "$d: $(cd "$B" && ls -- *-"$d".json 2>/dev/null | sed -E "s/-$d\.json//" | tr '\n' ' ')"
    done
    exit 0 ;;
esac

# 되돌릴 파일 목록 만들기: "원본경로|대상이름"
pairs=()
if [ -f "$1" ]; then
  src="$1"; base=$(basename "$src")
  case "$base" in
    *confess_state*) target=confess_state.json ;; *usage_log*) target=usage_log.json ;; *state*) target=state.json ;;
    *) die "파일 이름에 state / confess_state / usage_log 가 들어 있어야 어느 기록인지 알 수 있어요: $base" ;;
  esac
  if [[ "$src" == *.gz ]]; then gunzip -c "$src" > "/tmp/restore-$target" || die "압축 풀기 실패"; src="/tmp/restore-$target"; fi
  pairs+=("$src|$target")
elif [[ "$1" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
  day=$1; only=${2:-all}
  for k in state confess_state usage_log; do
    case "$only" in all) ;; state) [ "$k" = state ] || continue ;; confess) [ "$k" = confess_state ] || continue ;;
      usage) [ "$k" = usage_log ] || continue ;; *) die "두 번째 칸은 state, confess, usage 중 하나예요" ;; esac
    [ -f "$B/$k-$day.json" ] && pairs+=("$B/$k-$day.json|$k.json")
  done
  [ ${#pairs[@]} -gt 0 ] || die "$day 백업이 없어요. restore.sh list 로 날짜를 확인해 주세요"
else
  die "날짜(2026-12-19 형식)나 파일 경로를 적어 주세요. restore.sh list 로 목록 확인"
fi

for p in "${pairs[@]}"; do valid "${p%%|*}" || die "${p%%|*} 가 올바른 기록 파일이 아니에요. 다른 날짜를 골라 주세요"; done

ts=$(date +%Y%m%d-%H%M%S)
$SVC stop epilogue-bot || die "봇을 끄지 못했어요"
mkdir -p "$B"; chmod 700 "$B"
for p in "${pairs[@]}"; do
  src=${p%%|*}; t=${p##*|}
  [ -f "$D/$t" ] && cp "$D/$t" "$B/before-restore-$ts-$t"
  cp "$src" "$D/$t.tmp" && mv -f "$D/$t.tmp" "$D/$t" && echo "✅ $t ← $(basename "$src")"
  [ "$(id -u)" = 0 ] && chown "${EPILOGUE_OWNER:-ubuntu}:${EPILOGUE_OWNER:-ubuntu}" "$D/$t"  # sudo 로 돌려도 봇(ubuntu)이 쓸 수 있게
done
rm -f /tmp/restore-*.json
$SVC start epilogue-bot
sleep "${RESTORE_WAIT_SEC:-15}"
echo "서비스: $($SVC is-active epilogue-bot)"
echo "복구 전 기록은 $B/before-restore-$ts-* 에 보관했어요 (되돌리려면 그 파일로 다시 restore.sh)"
