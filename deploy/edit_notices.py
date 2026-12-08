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
    ("1579818160452804679", "guide-raid.png",
     "📢 **레이드 입장 기록이 생겼어요!**\n입장하면 아래 버튼판에서 레이드 버튼만 눌러 주세요. "
     "알림은 🔔 누른 사람만 받아요 (DM 없음).\n사용법은 그림 한 장으로 👇"),
    ("1579820180798709772", "guide-dist.png",
     "💰 **분배금 체크가 버튼으로 바뀌었어요!**\n보낸 뒤 그 사람 버튼만 누르면 바로 ✅. 내 분배금은 `/미지급` 👇"),
]


def patch(mid, fname, text, img_dir):
    b = uuid.uuid4().hex
    payload = {"content": text, "allowed_mentions": {"parse": []},
               "attachments": [{"id": 0, "filename": fname}]}
    data = open(os.path.join(img_dir, fname), "rb").read()
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
            f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{fname}\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"{bot.API}/channels/{CH}/messages/{mid}", data=body, method="PATCH", headers={
        "Authorization": "Bot " + bot.bot_token(), "User-Agent": "DiscordBot (epilogue-ops, 1.0)",
        "Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        print("수정 완료", mid, r.status)


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "docs")
    for mid, fname, text in EDITS:
        patch(mid, fname, text, d)
