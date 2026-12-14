# 서버 운영 (오라클 무료 서버)

- Oracle Cloud Always Free(도쿄) VM `epilogue-bot` (VM.Standard.E2.1.Micro, 1GB). IP·키는 문서에 적지 않음(운영자가 보관).
- 접속: 오라클 콘솔 Cloud Shell에서 `ssh -i ~/.ssh/epilogue ubuntu@$(cat ~/epilogue-ip)`. Cloud Shell은 FIPS 모드라 ed25519 불가 → RSA 키. 콘솔 로그인은 몇 시간이면 풀리므로 서버 작업 때마다 운영자에게 재로그인 요청.
- 구성: `/home/ubuntu/epilogue-bot`(main 브랜치), systemd `epilogue-bot`, 비밀값 `/etc/epilogue-bot.env`(운영자가 `deploy/set-secrets.sh`로 직접 입력), 상태 `/var/lib/epilogue-bot/state.json`.
- 갱신·점검 한 줄: `ssh -i ~/.ssh/epilogue ubuntu@$(cat ~/epilogue-ip) 'cd ~/epilogue-bot && git pull -q origin main && bash deploy/update.sh'`. 재시작 직후 명령 동기화로 ~40초간 응답이 느릴 수 있음.
- Cloud Shell에서 raw.githubusercontent 브랜치 주소는 캐시되므로 커밋 SHA 주소로 받기.
- 서버가 멈췄을 때 임시 복구: `run.yml`의 `if: false`를 되돌려 GitHub Actions로 실행(단, 서버 봇과 동시 실행 금지).
- 공지·버튼판·일정표는 파티-공지 채널에 게시. 코드 반영 후 `update.sh`가 `raid_intro.py auto`로 기존 버튼판을 새 글 없이 PATCH.
