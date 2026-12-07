#!/bin/bash
# 오라클 VM 첫 부팅 때 자동 실행 (cloud-init): 코드 받고 설치까지. 토큰은 나중에 직접 넣음.
set -eux
apt-get update -y
apt-get install -y git python3-venv
sudo -u ubuntu git clone -b server-live-buttons https://github.com/toy123-lgtm/epilogue-bot /home/ubuntu/epilogue-bot
sudo -u ubuntu bash /home/ubuntu/epilogue-bot/deploy/setup.sh
touch /var/lib/epilogue-bot/.installed
