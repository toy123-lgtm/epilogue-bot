#!/usr/bin/env python3
"""공지 2개(레이드·분배금)를 짧은 문구 + 사용법 그림으로 수정 (서버에서 1회). 새 글은 안 올림."""
import json
import os
import sys
import urllib.request
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402

CH = "1565357613644914830"
EDITS = [
    ("1579818160452804679", ["guide-raid.png", "guide-week.png", "raid-month-real.png"],
     "📢 **레이드 입장 기록이 생겼어요!**\n"
     "입장하면 아래 버튼판에서 레이드 버튼만 눌러 주세요. 알림은 🔔 누른 사람만 받아요 (DM 없음).\n"
     "🆕 다른 파티로 갔으면 카드에서 '내 기록 빼기'를 누르세요. 나만 '빠짐'으로 표시되고 다른 사람 기록은 그대로예요.\n"
     "🆕 쿨타임 중인 레이드는 중복 기록이 안 돼요.\n"
     "🆕 주간 일정표의 📅 이번 달 달력 버튼을 누르면 나에게만 달력이 보여요.\n"
     "사용법 · 주간 일정표 · 월간 달력은 이렇게 보여요 👇"),
]


def patch(mid, fnames, text, img_dir):
    b = uuid.uuid4().hex
    payload = {"content": text, "allowed_mentions": {"parse": []},
               "attachments": [{"id": i, "filename": f} for i, f in enumerate(fnames)]}
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
            f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n").encode()
    for i, f in enumerate(fnames):
        body += (f"--{b}\r\nContent-Disposition: form-data; name=\"files[{i}]\"; filename=\"{f}\"\r\n"
                 f"Content-Type: image/png\r\n\r\n").encode() + open(os.path.join(img_dir, f), "rb").read() + b"\r\n"
    body += f"--{b}--\r\n".encode()
    req = urllib.request.Request(f"{bot.API}/channels/{CH}/messages/{mid}", data=body, method="PATCH", headers={
        "Authorization": "Bot " + bot.bot_token(), "User-Agent": "DiscordBot (epilogue-ops, 1.0)",
        "Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        print("수정 완료", mid, r.status, len(json.load(r).get("attachments", [])), "장")

if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "docs")
    for mid, fname, text in EDITS:
        patch(mid, fname, text, d)
