#!/usr/bin/env python3
"""에필로그 디스코드 감사 로그 감시 (누가 서버 설정을 바꿨는지).

권한·역할·채널 삭제·추방·차단·봇 추가·웹훅 생성처럼 위험한 변경을 감사 로그에서 읽어
운영진 로그 채널(epilogue_config.json 의 log_channel_id)에 임베드로 남긴다.
서버에서 30분마다 실행(deploy/audit-watch.sh). 표준 라이브러리만 사용한다.
멤버별 역할 변경은 epilogue_bot.py 의 audit 이 따로 남기므로 여기서는 뺀다.

사용법: python epilogue_audit_watch.py [epilogue_config.json]
환경변수:
  DISCORD_TOKEN (필수)
  DRY_RUN            기본 true. true 면 게시하지 않고 출력만 한다.
  LOOKBACK_HOURS     기본 6. 이 시간 안의 기록만 본다.
  ONLY_RISKY         기본 true. 위험 표시(⚠️)된 변경만 올린다.
  STAFF_ROLE         기본 "운영진". 이 역할 부여/회수는 빨간색으로 강조.
  INCLUDE_BOT_ACTORS 기본 false. false 면 봇이 한 작업은 제외.

중복 방지: 로그 채널의 최근 메시지 푸터("audit:<id>")를 읽어 이미 올린 기록은 건너뛴다.
필요한 봇 권한: 감사 로그 보기, 로그 채널의 보기·기록 보기·메시지 보내기·링크 첨부.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "https://discord.com/api/v10"
EPOCH = 1420070400000  # Discord snowflake epoch (ms)

# 감사 로그 action_type -> (표시 이름, 항상 위험 표시 여부)
ACTIONS = {
    1: ("서버 설정 변경", True),
    10: ("채널 생성", False),
    11: ("채널 설정 변경", False),
    12: ("채널 삭제", True),
    13: ("채널 권한 추가", True),
    14: ("채널 권한 변경", True),
    15: ("채널 권한 삭제", True),
    20: ("멤버 추방", True),
    22: ("멤버 차단", True),
    23: ("차단 해제", False),
    24: ("멤버 정보 변경", False),
    25: ("멤버 역할 변경", False),
    28: ("봇 추가", True),
    30: ("역할 생성", False),
    31: ("역할 설정 변경", False),
    32: ("역할 삭제", True),
    50: ("웹훅 생성", True),
    51: ("웹훅 변경", False),
    52: ("웹훅 삭제", False),
}

# 비트 -> 한글 권한 이름
PERM_NAMES = {
    0: "초대 코드 만들기", 1: "멤버 추방하기", 2: "멤버 차단하기", 3: "관리자",
    4: "채널 관리하기", 5: "서버 관리하기", 6: "반응 추가하기", 7: "감사 로그 보기",
    8: "우선 발언권", 9: "영상", 10: "채널 보기", 11: "메시지 보내기",
    12: "TTS 메시지 보내기", 13: "메시지 관리하기", 14: "링크 첨부", 15: "파일 첨부",
    16: "메시지 기록 보기", 17: "@everyone 멘션", 18: "외부 이모티콘 사용",
    19: "서버 인사이트 보기", 20: "연결", 21: "말하기", 22: "멤버 음소거",
    23: "멤버 헤드셋 음소거", 24: "멤버 이동", 25: "음성 활동 감지",
    26: "별명 변경하기", 27: "별명 관리하기", 28: "역할 관리하기", 29: "웹훅 관리하기",
    30: "이모티콘 관리하기", 31: "앱 명령어 사용", 32: "발언 요청",
    33: "이벤트 관리하기", 34: "스레드 관리하기", 35: "공개 스레드 만들기",
    36: "비공개 스레드 만들기", 37: "외부 스티커 사용", 38: "스레드에서 메시지 보내기",
    39: "활동 시작하기", 40: "멤버 타임아웃", 46: "음성 메시지 보내기",
}

NOISY_CHANNEL_KEYS = {
    "position", "topic", "nsfw", "rate_limit_per_user", "flags",
    "default_auto_archive_duration", "last_message_id", "bitrate", "user_limit",
    "rtc_region", "video_quality_mode", "default_thread_rate_limit_per_user",
}
MEANINGFUL_ROLE_KEYS = {"permissions", "name"}


def env_bool(name, default):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "y")


def snowflake_ms(sid):
    return (int(sid) >> 22) + EPOCH


class Discord:
    def __init__(self, token):
        self.token = token

    def call(self, method, path, body=None):
        url = API + path
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(5):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", "Bot " + self.token)
            req.add_header("User-Agent", "DiscordBot (epilogue-audit-watch, 1.0)")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                payload = e.read().decode("utf-8", "replace")
                if e.code == 429:
                    try:
                        wait = float(json.loads(payload).get("retry_after", 2))
                    except Exception:
                        wait = 2.0
                    time.sleep(wait + 0.5)
                    continue
                raise RuntimeError("HTTP %s %s %s: %s" % (e.code, method, path, payload[:300]))
        raise RuntimeError("재시도 초과: %s %s" % (method, path))


def perm_diff(old, new):
    """(추가된 권한 이름 목록, 제거된 권한 이름 목록)"""
    old = int(old or 0)
    new = int(new or 0)
    added = new & ~old
    removed = old & ~new
    def names(mask):
        out = []
        for bit in range(64):
            if mask >> bit & 1:
                out.append(PERM_NAMES.get(bit, "권한비트%d" % bit))
        return out
    return names(added), names(removed)


def describe_entry(e, users, channels, roles, staff_role):
    """(필드 목록, 위험 여부) 를 돌려준다. 보고할 가치가 없으면 None."""
    at = e["action_type"]
    label, risky = ACTIONS[at]
    changes = {c["key"]: c for c in e.get("changes", [])}
    lines = []
    opts = e.get("options") or {}
    tid = e.get("target_id")

    def uname(uid):
        u = users.get(str(uid))
        return ("%s (<@%s>)" % (u.get("global_name") or u.get("username"), uid)) if u else "<@%s>" % uid

    def chname(cid):
        c = channels.get(str(cid))
        if c:
            return "#%s" % c["name"]
        nm = changes.get("name", {})
        return "#%s" % (nm.get("old_value") or nm.get("new_value") or cid)

    if at in (10, 11, 12):
        if at == 11 and set(changes) <= NOISY_CHANNEL_KEYS:
            return None
        lines.append("채널: %s" % chname(tid))
        for k, c in changes.items():
            if k in NOISY_CHANNEL_KEYS or k in ("permission_overwrites",):
                continue
            lines.append("%s: %s → %s" % (k, c.get("old_value", "-"), c.get("new_value", "-")))
    elif at in (13, 14, 15):
        who = opts.get("role_name") or opts.get("id")
        target = roles.get(str(opts.get("id")), {}).get("name") or who
        if str(opts.get("type")) == "1":
            target = uname(opts.get("id"))
        lines.append("채널: %s" % chname(tid))
        lines.append("대상: %s" % target)
        for key, ko in (("allow", "허용"), ("deny", "거부")):
            c = changes.get(key)
            if not c:
                continue
            add, rem = perm_diff(c.get("old_value"), c.get("new_value"))
            if add:
                lines.append("%s 추가: %s" % (ko, ", ".join(add)))
            if rem:
                lines.append("%s 해제: %s" % (ko, ", ".join(rem)))
    elif at in (30, 31, 32):
        rname = roles.get(str(tid), {}).get("name") or (changes.get("name", {}).get("old_value")) or str(tid)
        if at == 31 and not (set(changes) & MEANINGFUL_ROLE_KEYS):
            return None
        lines.append("역할: %s" % rname)
        if "permissions" in changes:
            c = changes["permissions"]
            add, rem = perm_diff(c.get("old_value"), c.get("new_value"))
            if add:
                lines.append("권한 추가: %s" % ", ".join(add))
            if rem:
                lines.append("권한 제거: %s" % ", ".join(rem))
            if "관리자" in add or rname == "@everyone":
                risky = True
        if "name" in changes:
            c = changes["name"]
            lines.append("이름: %s → %s" % (c.get("old_value", "-"), c.get("new_value", "-")))
    elif at == 25:
        lines.append("대상: %s" % uname(tid))
        for key, ko in (("$add", "부여"), ("$remove", "회수")):
            for r in changes.get(key, {}).get("new_value", []) or []:
                lines.append("역할 %s: %s" % (ko, r.get("name")))
                if r.get("name") == staff_role:
                    risky = True
    elif at == 24:
        lines.append("대상: %s" % uname(tid))
        for k, c in changes.items():
            lines.append("%s: %s → %s" % (k, c.get("old_value", "-"), c.get("new_value", "-")))
        if "communication_disabled_until" in changes:
            risky = True
    elif at in (20, 22, 23):
        lines.append("대상: %s" % uname(tid))
        if e.get("reason"):
            lines.append("사유: %s" % e["reason"])
    elif at == 28:
        lines.append("추가된 봇: %s" % uname(tid))
    elif at == 1:
        for k, c in changes.items():
            lines.append("%s: %s → %s" % (k, c.get("old_value", "-"), c.get("new_value", "-")))
    else:
        lines.append("대상 ID: %s" % tid)
        for k, c in changes.items():
            lines.append("%s: %s → %s" % (k, c.get("old_value", "-"), c.get("new_value", "-")))
    return lines, risky


def fetch_entries(dc, gid, cutoff_ms):
    entries, users, before = [], {}, None
    for _ in range(5):
        path = "/guilds/%s/audit-logs?limit=100" % gid
        if before:
            path += "&before=%s" % before
        page = dc.call("GET", path)
        for u in page.get("users", []):
            users[u["id"]] = u
        batch = page.get("audit_log_entries", [])
        if not batch:
            break
        entries.extend(batch)
        before = batch[-1]["id"]
        if snowflake_ms(before) < cutoff_ms or len(batch) < 100:
            break
    return entries, users


def posted_ids(dc, channel_id):
    ids = set()
    for m in dc.call("GET", "/channels/%s/messages?limit=100" % channel_id) or []:
        for emb in m.get("embeds", []):
            txt = (emb.get("footer") or {}).get("text", "")
            if txt.startswith("audit:"):
                ids.add(txt[6:].strip())
    return ids


def main():
    token = os.environ.get("DISCORD_TOKEN", "").strip().strip("\"'")
    if not token:
        sys.exit("DISCORD_TOKEN 환경변수가 없습니다.")
    with open(sys.argv[1] if len(sys.argv) > 1 else "epilogue_config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    gid, log_id = str(cfg["guild_id"]), str(cfg["log_channel_id"])

    dry = env_bool("DRY_RUN", "true")
    lookback_h = float(os.environ.get("LOOKBACK_HOURS", "6"))
    staff_role = os.environ.get("STAFF_ROLE", "운영진")
    include_bots = env_bool("INCLUDE_BOT_ACTORS", "false")
    # 멤버 닉네임·역할 변경(24, 25)은 '수동 역할 변경' 로그와 겹쳐서 기본으로 뺀다.
    skip_types = {int(x) for x in os.environ.get("SKIP_ACTION_TYPES", "24,25").split(",") if x.strip()}

    dc = Discord(token)
    chans = dc.call("GET", "/guilds/%s/channels" % gid)
    roles = {r["id"]: r for r in dc.call("GET", "/guilds/%s/roles" % gid)}
    channels = {c["id"]: c for c in chans}
    log = channels.get(log_id)
    if not log:
        sys.exit("로그 채널 ID %s 를 서버에서 찾지 못했습니다. (봇이 볼 수 있는 채널인지 확인)" % log_id)
    print("로그 채널: #%s | DRY_RUN=%s | 최근 %.0f시간" % (log["name"], dry, lookback_h))

    cutoff = int(time.time() * 1000 - lookback_h * 3600 * 1000)
    only_risky = env_bool("ONLY_RISKY", "true")
    entries, users = fetch_entries(dc, gid, cutoff)
    seen = posted_ids(dc, log["id"])

    todo = []
    for e in entries:
        if e["action_type"] not in ACTIONS or e["action_type"] in skip_types:
            continue
        if snowflake_ms(e["id"]) < cutoff or e["id"] in seen:
            continue
        actor = users.get(str(e.get("user_id")), {})
        if actor.get("bot") and not include_bots:
            continue
        res = describe_entry(e, users, channels, roles, staff_role)
        if res is None or (only_risky and not res[1]):
            continue
        todo.append((e, actor, res))
    todo.sort(key=lambda t: int(t[0]["id"]))

    print("조회 %d건 / 새로 올릴 기록 %d건" % (len(entries), len(todo)))
    embeds = []
    for e, actor, (lines, risky) in todo:
        label = ACTIONS[e["action_type"]][0]
        who = actor.get("global_name") or actor.get("username") or str(e.get("user_id"))
        when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(snowflake_ms(e["id"]) / 1000 + 9 * 3600))
        title = ("⚠️ " if risky else "") + label
        desc = "실행자: %s (<@%s>)\n%s" % (who, e.get("user_id"), "\n".join(lines))
        print("- [%s KST] %s | %s | %s" % (when, title, who, " / ".join(lines)))
        embeds.append({
            "title": title,
            "description": desc[:1500],
            "color": 0xE74C3C if risky else 0xF39C12,
            "footer": {"text": "audit:%s" % e["id"]},
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(snowflake_ms(e["id"]) / 1000)),
        })
    # 한 메시지에 임베드 최대 10개(디스코드 한도, 합계 6000자)씩 묶어서 보낸다.
    batch, size = [], 0
    batches = []
    for emb in embeds:
        n = len(emb["title"]) + len(emb["description"]) + len(emb["footer"]["text"])
        if batch and (len(batch) == 10 or size + n > 5500):
            batches.append(batch)
            batch, size = [], 0
        batch.append(emb)
        size += n
    if batch:
        batches.append(batch)
    if not dry:
        for b in batches:
            dc.call("POST", "/channels/%s/messages" % log["id"], {"embeds": b, "allowed_mentions": {"parse": []}})
            time.sleep(1.2)
    if dry:
        print("DRY_RUN: 채널에 게시하지 않았습니다.")


if __name__ == "__main__":
    main()
