#!/usr/bin/env python3
"""에필로그 디스코드 운영 봇 (표준 라이브러리만 사용, 설치 불필요)

사용법: python epilogue_bot.py verify|audit|unpaid|poll|auto [config.json]
  verify = 가입-인증 글의 운영진 반응(✅/🎫)을 보고 역할 지급
  audit  = 감사 로그에서 수동 역할 변경(길드원/손님)을 찾아 로그 채널에 기록
  unpaid = 분배금 포럼의 미지급 글 목록 게시
  poll   = 일정-신청 채널에 이번 주말(금/토/일) 혼테일 참여 가능 시간 투표 게시
  auto   = verify + audit 실행, 월요일 17:00(KST) 이후 첫 실행 때 poll,
           월요일 21:00(KST) 이후 첫 실행 때 unpaid도 실행(각각 하루 1회)
환경변수:
  DISCORD_TOKEN  봇 토큰 (GitHub Secrets에 저장)
  DRY_RUN        기본 true. 'false'일 때만 실제로 역할 지급/메시지 게시/기록 저장
"""
import json
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://discord.com/api/v10"
DRY = os.environ.get("DRY_RUN", "true").strip().lower() != "false"
STATE_PATH = os.environ.get("EPILOGUE_STATE", "epilogue_state.json")


def api(method, path, body=None, reason=None):
    headers = {
        "Authorization": "Bot " + os.environ["DISCORD_TOKEN"],
        "User-Agent": "DiscordBot (epilogue-ops, 1.0)",
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if reason:
        headers["X-Audit-Log-Reason"] = urllib.parse.quote(reason)
    last_err = None
    for attempt in range(6):
        req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            payload = e.read()
            if e.code == 429:
                wait = float(json.loads(payload or b"{}").get("retry_after", 1))
                time.sleep(wait + 0.2)
                continue
            if e.code == 404:
                return None
            if e.code >= 500:  # 디스코드 서버 일시 오류는 재시도
                last_err = RuntimeError(f"{method} {path} -> {e.code}")
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"{method} {path} -> {e.code} {payload[:200]!r}")
        except (urllib.error.URLError, socket.timeout, TimeoutError, ssl.SSLError, ConnectionError) as e:
            # 핸드셰이크/읽기 타임아웃 등 일시적 네트워크 오류는 대기 후 재시도
            last_err = e
            time.sleep(3 * (attempt + 1))
            continue
    if last_err:
        raise RuntimeError(f"{method} {path}: 재시도 후에도 실패 ({last_err})")
    raise RuntimeError(f"{method} {path}: 요청 제한(429)이 계속됨")


def log(msg):
    print(("[DRY] " if DRY else "") + msg, flush=True)


def norm(s):
    """이모지 변형 선택자(U+FE0F)를 제거해 같은 이모지의 두 표기를 동일하게 취급."""
    return s.replace("️", "")


def notify(cfg, text):
    """운영진 로그 채널에 기록 (DRY_RUN이면 출력만)."""
    ch = cfg.get("log_channel_id") or cfg.get("report_channel_id")
    log(f"로그 전송 ({len(text.splitlines())}줄): " + text.splitlines()[0])  # 공개 저장소: 닉네임은 실행 로그에 남기지 않음
    if ch and not DRY:
        api("POST", f"/channels/{ch}/messages",
            {"content": text[:1900], "allowed_mentions": {"parse": []}})


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_state(state):
    if DRY:
        log(f"기록 저장 생략(미리보기): {state}")
        return
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def verify(cfg):
    """운영진이 가입-인증 글에 단 반응(✅/🎫/⚔️)을 보고 글쓴이에게 역할 지급."""
    g = cfg["guild_id"]
    ch = cfg["verify_channel_id"]
    staff = set(cfg["staff_role_ids"])
    rules = {norm(k): v for k, v in cfg["emoji_roles"].items()}
    cache = {}

    def member(uid):
        if uid not in cache:
            cache[uid] = api("GET", f"/guilds/{g}/members/{uid}")
        return cache[uid]

    def is_staff(user):
        if user.get("bot"):
            return False
        m = member(user["id"])
        return bool(m and staff & set(m["roles"]))

    msgs = api("GET", f"/channels/{ch}/messages?limit={cfg.get('scan_limit', 100)}") or []
    # 새 글에 안내 이모지를 미리 달아 운영진이 클릭만 하도록 함
    preset = cfg.get("auto_reactions", [])
    if preset:
        cutoff = (time.time() - cfg.get("auto_reaction_hours", 48) * 3600) * 1000
        for m in msgs:
            if m["author"].get("bot") or m.get("type", 0) not in (0, 19):
                continue
            if snow_ms(m["id"]) < cutoff:
                continue
            mine = {norm(r["emoji"]["name"]) for r in m.get("reactions", []) if r.get("me")}
            for name in preset:
                if norm(name) in mine:
                    continue
                log(f"{m['id']}: 안내 이모지 {name} 추가")
                if not DRY:
                    api("PUT", f"/channels/{ch}/messages/{m['id']}/reactions/{urllib.parse.quote(name)}/@me")
                    time.sleep(0.4)
    granted = 0
    events = []
    for m in msgs:
        author = m["author"]
        if author.get("bot"):
            continue
        for r in m.get("reactions", []):
            name = r["emoji"]["name"]
            rule = rules.get(norm(name))
            if not rule:
                continue
            emoji = urllib.parse.quote(name)
            users = api("GET", f"/channels/{ch}/messages/{m['id']}/reactions/{emoji}?limit=100") or []
            approver = next((u for u in users if is_staff(u)), None)
            if not approver:
                continue  # 운영진이 단 반응이 아님
            target = member(author["id"])
            if not target:
                log(f"건너뜀: {author['id']} 서버에 없음")
                break
            have = set(target["roles"])
            if have & set(rule.get("skip_if_has", [])):
                continue
            add = rule["add"]
            remove = [x for x in rule.get("remove", []) if x in have]
            if add in have and not remove:
                continue
            if add not in have:
                log(f"{author['id']}: {name} -> 역할 {add} 지급")
                if not DRY:
                    api("PUT", f"/guilds/{g}/members/{author['id']}/roles/{add}",
                        reason="에필로그 가입 인증 승인")
                granted += 1
                events.append(f"{name} <@{author['id']}> ({author['username']}) 역할 지급 <@&{add}> · 승인 <@{approver['id']}>")
            for rid in remove:
                log(f"{author['id']}: 역할 {rid} 회수")
                if not DRY:
                    api("DELETE", f"/guilds/{g}/members/{author['id']}/roles/{rid}",
                        reason="에필로그 가입 인증 승인")
            break  # 한 글에는 한 가지 반응만 처리
    log(f"verify 완료: 신규 지급 {granted}건")
    if events:
        notify(cfg, "📋 **가입 인증 처리**\n" + "\n".join(events))


def snow_ms(snowflake):
    return (int(snowflake) >> 22) + 1420070400000


def audit(cfg):
    """감사 로그에서 사람이 직접 한 역할 변경(길드원/손님/용병)을 찾아 로그 채널에 기록."""
    g = cfg["guild_id"]
    watch = set(cfg.get("audit_watch_role_ids") or [])
    if not watch:
        for rule in cfg["emoji_roles"].values():
            watch.add(rule["add"])
            watch.update(rule.get("remove", []))
            watch.update(rule.get("skip_if_has", []))
    me = api("GET", "/users/@me")["id"]
    try:
        data = api("GET", f"/guilds/{g}/audit-logs?action_type=25&limit=100") or {}
    except RuntimeError as e:
        if " 403 " in str(e):
            notify(cfg, "⚠️ 봇에 **감사 로그 보기** 권한이 없어 수동 역할 변경을 기록하지 못했습니다. "
                        "서버 설정 → 역할 → 에필로그 봇 → 권한에서 켜 주세요.")
            return
        raise
    entries = data.get("audit_log_entries", [])
    state = load_state()
    last = int(state.get("audit_last_id", 0))
    if last:
        new = [e for e in entries if int(e["id"]) > last]
    else:  # 첫 실행: 최근 48시간만 기록
        cutoff = (time.time() - 48 * 3600) * 1000
        new = [e for e in entries if snow_ms(e["id"]) >= cutoff]
    new.sort(key=lambda e: int(e["id"]))
    lines = []
    for e in new:
        actor = e.get("user_id")
        if actor == me:
            continue  # 봇이 한 변경은 verify 로그에 이미 있음
        add, rem = [], []
        for c in e.get("changes", []):
            ids = [x["id"] for x in c.get("new_value", [])]
            if c.get("key") == "$add":
                add += [i for i in ids if i in watch]
            elif c.get("key") == "$remove":
                rem += [i for i in ids if i in watch]
        if not add and not rem:
            continue
        parts = [f"지급 <@&{r}>" for r in add] + [f"회수 <@&{r}>" for r in rem]
        reason = f" · 사유: {e['reason']}" if e.get("reason") else ""
        lines.append(f"<@{actor}> → <@{e.get('target_id')}> {', '.join(parts)} "
                     f"(<t:{snow_ms(e['id']) // 1000}:f>){reason}")
    log(f"audit 완료: 새 수동 변경 {len(lines)}건")
    if lines:
        shown = lines[:12]
        extra = f"\n외 {len(lines) - 12}건" if len(lines) > 12 else ""
        notify(cfg, "📝 **수동 역할 변경**\n" + "\n".join(shown) + extra)
    if entries:
        state["audit_last_id"] = str(max(int(e["id"]) for e in entries))
        save_state(state)


def unpaid(cfg):
    """분배금 포럼에서 미지급/일부지급 태그 글을 모아 운영진 채널에 게시."""
    g = cfg["guild_id"]
    kws = cfg["unpaid_tag_keywords"]
    active = (api("GET", f"/guilds/{g}/threads/active") or {}).get("threads", [])
    sections = []
    total = 0
    for fid in cfg["forum_channel_ids"]:
        forum = api("GET", f"/channels/{fid}")
        if not forum:
            continue
        tags = {t["id"]: t["name"] for t in forum.get("available_tags", [])}
        target = {i for i, n in tags.items() if any(k in n for k in kws)}
        threads = [t for t in active if t.get("parent_id") == fid]
        archived = api("GET", f"/channels/{fid}/threads/archived/public?limit=100") or {}
        threads += archived.get("threads", [])
        hits = [t for t in threads if target & set(t.get("applied_tags", []))]
        if hits:
            lines = [f"**{forum['name']}** ({len(hits)}건)"]
            for t in hits:
                tag_names = ", ".join(tags[i] for i in t.get("applied_tags", []) if i in target)
                lines.append(f"- <#{t['id']}> {tag_names}")
            sections.append("\n".join(lines))
            total += len(hits)
    if total:
        text = "🔴 **분배금 미지급 현황**\n\n" + "\n\n".join(sections)
    else:
        text = "🟢 **분배금 미지급 현황**: 미지급 건 없음"
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 1900:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    for c in chunks:
        log(f"게시 -> 채널 {cfg['report_channel_id']}:\n{c}")
        if not DRY:
            api("POST", f"/channels/{cfg['report_channel_id']}/messages",
                {"content": c, "allowed_mentions": {"parse": []}})
    log(f"unpaid 완료: {total}건")


def poll(cfg):
    """일정-신청 채널에 이번 주말(금/토/일) 혼테일 참여 가능 시간대 투표를 게시."""
    from datetime import datetime, timedelta, timezone
    pc = cfg.get("poll", {})
    ch = pc.get("channel_id")
    if not ch:  # 채널 ID가 없으면 이름으로 찾음
        key = pc.get("channel_name", "일정-신청")
        chans = api("GET", f"/guilds/{cfg['guild_id']}/channels") or []
        hit = [c for c in chans if c.get("type") == 0 and key in c.get("name", "")]
        if len(hit) != 1:
            raise RuntimeError(f"투표 채널 '{key}'을(를) {len(hit)}개 찾음. 설정의 poll.channel_id를 지정해 주세요.")
        ch = hit[0]["id"]
    kst = datetime.now(timezone(timedelta(hours=9)))
    fri = kst.date() + timedelta(days=(4 - kst.weekday()) % 7)
    sun = fri + timedelta(days=2)
    dates = f"{fri.month}/{fri.day}~{sun.month}/{sun.day}"
    question = pc.get("question", "이번 주말({dates}) 혼테일 가능한 시간대를 모두 골라 주세요 (금/토/일 저녁)")
    answers = pc.get("answers") or [f"{d} ({t})" for d in ("금", "토", "일")
                                    for t in ("18-20", "20-22", "22-24")] + ["불참 or 별도 일정 조율 DM"]
    body = {
        "poll": {
            "question": {"text": question.format(dates=dates)[:300]},
            "answers": [{"poll_media": {"text": a[:55]}} for a in answers[:10]],
            "duration": int(pc.get("duration_hours", 72)),
            "allow_multiselect": True,
        },
        "allowed_mentions": {"parse": [], "roles": []},
    }
    mention = pc.get("mention_role_id")
    if mention:
        body["content"] = f"<@&{mention}>"
        body["allowed_mentions"]["roles"] = [mention]
    log(f"투표 게시 -> 채널 {ch}: {body['poll']['question']['text']} / 항목 {len(answers[:10])}개")
    if not DRY:
        api("POST", f"/channels/{ch}/messages", body)
        notify(cfg, f"🗳️ **주말 혼테일 투표 게시** <#{ch}> ({dates}, {body['poll']['duration']}시간)")
    log("poll 완료")


def check(cfg):
    """투표 채널에서 봇 권한과 멘션 역할 설정을 읽기만 해서 점검 (아무것도 바꾸지 않음)."""
    g = cfg["guild_id"]
    pc = cfg.get("poll", {})
    chans = api("GET", f"/guilds/{g}/channels") or []
    ch = pc.get("channel_id")
    if ch:
        c = next((x for x in chans if x["id"] == ch), None)
    else:
        hit = [x for x in chans if x.get("type") == 0 and pc.get("channel_name", "일정-신청") in x.get("name", "")]
        print(f"채널 후보 {len(hit)}개: {[x['name'] for x in hit]}")
        c = hit[0] if len(hit) == 1 else None
    if not c:
        print("❌ 투표 채널을 하나로 특정하지 못함")
        return
    roles = {r["id"]: r for r in api("GET", f"/guilds/{g}/roles") or []}
    me = api("GET", "/users/@me")["id"]
    m = api("GET", f"/guilds/{g}/members/{me}")
    perms = int(roles[g]["permissions"])
    for rid in m["roles"]:
        perms |= int(roles[rid]["permissions"])
    admin = bool(perms & (1 << 3))
    ow = {o["id"]: o for o in c.get("permission_overwrites", [])}
    def apply(o):
        nonlocal perms
        perms = (perms & ~int(o["deny"])) | int(o["allow"])
    if g in ow:
        apply(ow[g])
    a = d = 0
    for rid in m["roles"]:
        if rid in ow:
            a |= int(ow[rid]["allow"]); d |= int(ow[rid]["deny"])
    perms = (perms & ~d) | a
    if me in ow:
        apply(ow[me])
    print(f"채널: {c['name']} / 봇 역할: {[roles[r]['name'] for r in m['roles']]} / 관리자: {admin}")
    for name, bit in (("채널 보기", 10), ("메시지 보내기", 11), ("모든 역할 멘션", 17), ("투표 만들기", 49)):
        print(("✅ " if admin or perms & (1 << bit) else "❌ ") + name)
    rid = pc.get("mention_role_id")
    if rid:
        r = roles.get(rid)
        print(f"멘션 역할: {r['name'] if r else '없음'} / 누구나 멘션 가능: {r and r.get('mentionable')}")


def main():
    from datetime import datetime, timezone
    tasks = ("verify", "audit", "unpaid", "poll", "check", "auto")
    if len(sys.argv) < 2 or sys.argv[1] not in tasks:
        sys.exit("사용법: python epilogue_bot.py verify|audit|unpaid|poll|auto [config.json]")
    with open(sys.argv[2] if len(sys.argv) > 2 else "config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    task = sys.argv[1]
    errors = []

    def run(name, fn):
        try:
            fn(cfg)
            return True
        except Exception as e:  # 한 작업이 실패해도 다음 작업은 계속, 오류는 로그 채널에 남김
            errors.append(e)
            try:
                notify(cfg, f"⚠️ **에필로그 봇 오류** ({name}): {str(e)[:500]}")
            except Exception:
                pass
            return False

    if task == "check":
        check(cfg)
        return
    if task in ("verify", "auto"):
        run("verify", verify)
    if task in ("audit", "auto"):
        run("audit", audit)
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    st = load_state()
    # 월요일 17:00 KST(= 08:00 UTC) 이후 첫 실행 때 주말 투표 1회 게시
    poll_due = (task == "auto" and cfg.get("poll", {}).get("enabled", True)
                and now.weekday() == 0 and now.hour >= 8 and st.get("poll_last") != today)
    if task == "poll" or poll_due:
        if run("poll", poll) and poll_due and not DRY:
            st = load_state()
            st["poll_last"] = today  # 같은 날 중복 게시 방지
            save_state(st)
    st = load_state()
    due = task == "auto" and now.weekday() == 0 and now.hour >= 12 and st.get("unpaid_last") != today
    if task == "unpaid" or due:
        if run("unpaid", unpaid) and due and not DRY:
            st = load_state()
            st["unpaid_last"] = today  # 같은 날 중복 게시 방지 (5분 간격 실행 대비)
            save_state(st)
    if errors:
        raise errors[0]


if __name__ == "__main__":
    main()
