#!/usr/bin/env python3
"""레이드 입장 기록 첫 세팅 (서버에서 1회): 공지 + 버튼판 + 주간 일정표 게시·고정
  채널 찾기:  .venv/bin/python deploy/raid_intro.py
  게시:       .venv/bin/python deploy/raid_intro.py 채널ID
  자동:       .venv/bin/python deploy/raid_intro.py auto   ('파티퀘스트' 카테고리의 '공지' 채널, 이미 했으면 건너뜀)
환경변수는 /etc/epilogue-bot.env 를 그대로 씀 (sudo -E 또는 set -a; . /etc/epilogue-bot.env)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_cool as cool  # noqa: E402

NOTICE = """📢 **레이드 입장 기록 기능이 생겼어요!**

레이드마다 다시 들어갈 수 있는 시간(자쿰 24시간, 나머지 7일)을 봇이 대신 기억해 줘요.

**1. 입장하면 한 명만 기록 🖐️**
아래 버튼판에서 레이드 버튼 → 같이 들어간 사람 고르기 → 끝!
혼테일은 길드 전체라 버튼만 누르면 돼요.

**2. 알림은 원하는 사람만 🔔**
올라온 파티 카드에서 🔔 알림 받기를 누르면, 다시 입장할 수 있을 때 여기서 멘션해 드려요. 안 누르면 조용해요. DM은 안 가요!

**3. 일정 보기 📅**
• 고정된 **주간 일정표**: 봇이 알아서 계속 갱신해요
• 일정표의 📅 **이번 달 달력** 버튼 또는 `/달력`: 이번 달 달력 (나만 보여요)
• `/쿨타임`: 내 레이드별 다음 입장 시각 (나만 보여요)

시각을 잘못 눌렀으면 카드의 🕘 시각 수정을 눌러 주세요 🙏"""


def main():
    with open("epilogue_config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    if len(sys.argv) < 2:
        chans = bot.api("GET", f"/guilds/{cfg['guild_id']}/channels") or []
        cats = {c["id"]: c["name"] for c in chans if c["type"] == 4}
        for c in sorted(chans, key=lambda c: (c.get("parent_id") or "", c.get("position", 0))):
            if c["type"] in (0, 5):
                print(c["id"], cats.get(c.get("parent_id"), "-"), "/", c["name"])
        return
    ch = sys.argv[1]
    if ch == "auto":
        if (bot.load_state().get("raid") or {}).get("board"):
            print("공지·버튼판·일정표: 이미 올라가 있어 건너뜀")
            return
        chans = bot.api("GET", f"/guilds/{cfg['guild_id']}/channels") or []
        cats = {c["id"] for c in chans if c["type"] == 4 and "파티퀘스트" in c["name"]}
        hit = [c for c in chans if c["type"] in (0, 5) and c.get("parent_id") in cats and "공지" in c["name"]]
        if len(hit) != 1:
            print(f"공지 채널을 {len(hit)}개 찾아 자동 게시 안 함:", [c["name"] for c in hit])
            return
        ch = hit[0]["id"]
        print("게시 채널:", hit[0]["name"])
    none = {"parse": []}
    ids = []
    ids.append(bot.api("POST", f"/channels/{ch}/messages", {"content": NOTICE, "allowed_mentions": none})["id"])
    ids.append(bot.api("POST", f"/channels/{ch}/messages", cool.panel(cfg))["id"])
    board = bot.api("POST", f"/channels/{ch}/messages", {"content": "📅 일정표 준비 중…", "allowed_mentions": none})
    ids.append(board["id"])
    cool.set_board(cfg, ch, board["id"])
    for mid in ids[1:]:
        try:
            bot.api("PUT", f"/channels/{ch}/pins/{mid}")
            print("고정 완료", mid)
        except RuntimeError as e:
            print("고정 실패(메시지 관리 권한 필요):", str(e)[:120])
    print("게시 완료", ids)


if __name__ == "__main__":
    main()
