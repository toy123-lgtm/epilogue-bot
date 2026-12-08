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

NOTICE = """📢 **레이드 입장 기록 사용법** (12/9 업데이트)
입장하면 버튼판에서 한 명만 레이드 버튼 → 같이 간 사람 고르기.
🔒 파티원만 보이는 스레드에 카드가 생겨요. 🔔 누른 사람만 다시 입장 가능할 때 멘션해요 (DM 없음).
🙈 일정표 버튼·`/달력`·`/쿨타임`은 내가 간 파티만 나에게만 보여요.
↩️ 다른 파티로 갔으면 '내 기록 빼기', 시각이 틀렸으면 '🕘 시각 수정'.
🚫 쿨타임 중엔 중복 기록이 안 돼요. 🗼 네오도쿄(7일)가 생겼고 혼테일은 빠졌어요.
그림으로 보기 👇"""
# 예전 공지 머리말: 반영 때 이 글들도 위 NOTICE로 맞춤 (그림 첨부는 그대로)
OLD_HEADS = ("📢 **레이드 입장 기록 기능이 생겼어요!**", "📢 **레이드 입장 기록이 생겼어요!**")


def refresh(cfg):
    """이미 올린 공지·버튼판을 새 글 없이 최신 내용으로 고침 (레이드 목록·문구가 바뀌었을 때). 바뀐 게 없으면 그대로."""
    b = (bot.load_state().get("raid") or {}).get("board") or {}
    ch = b.get("ch")
    if not ch:
        return
    me = bot.api("GET", "/users/@me")["id"]
    msgs = (bot.api("GET", f"/channels/{ch}/messages?limit=100") or []) + (bot.api("GET", f"/channels/{ch}/pins") or [])
    want = {"🗓️ **레이드 입장 기록**": cool.panel(cfg),
            "📢 **레이드 입장 기록 사용법**": {"content": NOTICE, "allowed_mentions": {"parse": []}}}
    for h in OLD_HEADS:
        want[h] = want["📢 **레이드 입장 기록 사용법**"]
    done = set()
    for m in msgs:
        if m["author"]["id"] != me or m["id"] in done:
            continue
        for head, body in want.items():
            if (m.get("content") or "").startswith(head):
                done.add(m["id"])
                same = m["content"] == body["content"] and (
                    "components" not in body
                    or [[c.get("custom_id") for c in row.get("components", [])] for row in m.get("components", [])]
                    == [[c.get("custom_id") for c in row["components"]] for row in body["components"]])
                if same:
                    continue
                bot.api("PATCH", f"/channels/{ch}/messages/{m['id']}", body)
                print("고침:", head, m["id"])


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
            print("공지·버튼판·일정표: 이미 올라가 있음 (내용이 바뀌었으면 고침)")
            refresh(cfg)
            n = cool.migrate_private(cfg)
            if n:
                print(f"공개 입장 카드 {n}개를 파티원 전용 스레드로 옮김")
            n = cool.prune_gone(cfg)
            if n:
                print(f"지워진 파티 스레드의 입장 기록 {n}개 정리")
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
