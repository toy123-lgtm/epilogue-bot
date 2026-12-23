#!/usr/bin/env python3
"""CHECK_WEBHOOK 이 가리키는 채널을 운영진만 볼 수 있는지 확인. 맞으면 0, 아니거나 확인 못 하면 1.

backup.sh 가 기록을 서버 밖으로 보낼 때마다 먼저 부른다. 아래를 모두 만족해야 한다.
- 에필로그 서버의 채널이다.
- @everyone 에게 '채널 보기'가 막혀 있다.
- 보기를 다시 열어 준 역할은 운영진·봇 역할뿐이다.
- 보기를 따로 열어 준 사람은 운영진 역할이 있거나 봇이다.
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


def is_private(channel, roles, staff_ids, guild_id, get_member):
    rows = channel.get("permission_overwrites") or []
    everyone = next((o for o in rows if str(o["id"]) == guild_id), None)
    if not everyone or not int(everyone.get("deny", 0)) & VIEW:
        return False
    allowed = staff_ids | {str(r["id"]) for r in roles if r.get("managed")}
    for o in rows:
        oid = str(o["id"])
        if oid == guild_id or not int(o.get("allow", 0)) & VIEW:
            continue
        if int(o.get("type", 0)) == 0:
            if oid not in allowed:
                return False
        else:
            m = get_member(oid)
            if not (m.get("user") or {}).get("bot") and not staff_ids & set(map(str, m.get("roles") or [])):
                return False
    return True


def main():
    clean = lambda k: os.environ.get(k, "").strip().strip("\"'")
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        guild_id = str(cfg["guild_id"])
        hook = get(clean("CHECK_WEBHOOK"))
        api = lambda path: get(API + path, clean("DISCORD_TOKEN"))
        channel = api("/channels/%s" % hook["channel_id"])
        roles = api("/guilds/%s/roles" % guild_id)
        ok = str(channel.get("guild_id")) == guild_id and is_private(
            channel, roles, set(map(str, cfg.get("staff_role_ids") or [])), guild_id,
            lambda uid: api("/guilds/%s/members/%s" % (guild_id, uid)))
    except Exception as e:  # 확인 못 하면 보내지 않는다 (주소가 섞일 수 있어 오류 종류만 출력)
        print("채널 확인 실패: %s" % type(e).__name__)
        return 1
    print("백업 채널: %s" % ("운영진 전용" if ok else "운영진 전용이 아님"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
