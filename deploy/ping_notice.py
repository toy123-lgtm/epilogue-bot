#!/usr/bin/env python3
"""레이드 공지에 답글로 @길드원 멘션 알림 1회 (서버에서 실행)."""
import json, os, sys, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402

CH, MID = "1565357613644914830", "1579818160452804679"
H = {"Authorization": "Bot " + bot.bot_token(), "User-Agent": "DiscordBot (epilogue-ops, 1.0)",
     "Content-Type": "application/json"}

def call(method, path, body=None):
    req = urllib.request.Request(bot.API + path, method=method, headers=H,
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

gid = call("GET", f"/channels/{CH}")["guild_id"]
roles = [r for r in call("GET", f"/guilds/{gid}/roles") if r["name"] == "길드원"]
print("길드원 역할", len(roles), "개")
if len(roles) != 1:
    sys.exit("역할이 1개가 아니라 중단")
rid = roles[0]["id"]
m = call("POST", f"/channels/{CH}/messages", {
    "content": f"<@&{rid}> 📢 레이드 입장 기록 기능이 생겼어요! 위 공지 그림 한 번씩 확인해 주세요 👆",
    "allowed_mentions": {"roles": [rid]},
    "message_reference": {"message_id": MID, "fail_if_not_exists": False}})
print("게시 완료", m["id"], "멘션됨" if rid in m.get("mention_roles", []) else "멘션 안 됨(권한 확인 필요)")
