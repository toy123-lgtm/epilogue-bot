#!/usr/bin/env python3
"""ALERT_WEBHOOK 채널이 운영진 전용인지 확인. 맞으면 0, 아니거나 확인 못 하면 1.

BACKUP_WEBHOOK 이 없을 때 backup.sh 가 고장 알림 채널로 기록을 보내기 전에 쓴다.
@everyone 에게 '채널 보기'가 막혀 있고, 보기를 다시 열어 준 역할이 운영진·봇 역할뿐이어야 한다.
웹훅 주소와 토큰은 출력하지 않는다.
"""
import json
import os
import sys
import urllib.request

API = "https://discord.com/api/v10"
VIEW = 1 << 10
CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "epilogue_config.json")


def get(url, token=None):
    req = urllib.request.Request(url, headers={"User-Agent": "DiscordBot (epilogue-ops, 1.0)"})
    if token:
        req.add_header("Authorization", "Bot " + token)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def is_private(channel, roles, staff_ids, guild_id):
    rows = channel.get("permission_overwrites") or []
    everyone = next((o for o in rows if str(o["id"]) == guild_id), None)
    if not everyone or not int(everyone.get("deny", 0)) & VIEW:
        return False
    bots = {r["id"] for r in roles if r.get("managed")}
    return all(str(o["id"]) in staff_ids or str(o["id"]) in bots for o in rows
               if int(o.get("type", 0)) == 0 and str(o["id"]) != guild_id and int(o.get("allow", 0)) & VIEW)


def main():
    clean = lambda k: os.environ.get(k, "").strip().strip("\"'")
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        guild_id = str(cfg["guild_id"])
        hook = get(clean("ALERT_WEBHOOK"))
        channel = get("%s/channels/%s" % (API, hook["channel_id"]), clean("DISCORD_TOKEN"))
        roles = get("%s/guilds/%s/roles" % (API, guild_id), clean("DISCORD_TOKEN"))
        ok = str(channel.get("guild_id")) == guild_id and is_private(
            channel, roles, set(map(str, cfg.get("staff_role_ids") or [])), guild_id)
    except Exception as e:  # 확인 못 하면 보내지 않는다 (주소가 섞일 수 있어 오류 종류만 출력)
        print("채널 확인 실패: %s" % type(e).__name__)
        return 1
    print("고장 알림 채널: %s" % ("운영진 전용" if ok else "운영진 전용이 아님"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
