#!/usr/bin/env python3
"""에필로그 디스코드 운영 봇 (표준 라이브러리만 사용, 설치 불필요)

사용법: python epilogue_bot.py verify|audit|unpaid|poll|auto [config.json]
  verify = 가입-인증 글의 운영진 반응(✅/🎫)을 보고 역할 지급
  audit  = 감사 로그에서 수동 역할 변경(길드원/손님)을 찾아 로그 채널에 기록
  unpaid = 분배금 포럼의 미지급 글 목록 게시
  poll   = 일정-신청 채널에 이번 주말(금/토/일) 혼테일 참여 가능 시간 투표 게시
  suggest= 최근 투표를 집계해 출발 가능 시간대를 운영진 채널에 제안 (목 17:00 KST 자동)
  check  = 투표 채널 권한 점검 (읽기만 함)
  remind = 목요일 제안의 출발 시간대 3시간 전, 그 시간대 투표자에게 일정-신청 채널에서 알림 (auto에 포함)
  auto   = verify + audit 실행, 월요일 17:00(KST) 이후 첫 실행 때 poll,
           월요일 21:00(KST) 이후 첫 실행 때 unpaid도 실행(각각 하루 1회)
환경변수:
  DISCORD_TOKEN  봇 토큰 (GitHub Secrets에 저장)
  SHEET_WEBHOOK  (선택) 출석 시트 Apps Script 웹 앱 주소(?key=… 포함). 있으면 출발 1시간 뒤 출석 자동 체크
  ALERT_WEBHOOK  (선택) 운영진 채널 웹훅 주소. 토큰 오류 등으로 봇이 멈추면 여기로 알림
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


class TokenError(RuntimeError):
    """봇 토큰이 없거나 디스코드가 거부함(401). 다른 작업도 모두 실패하므로 즉시 중단."""


def bot_token():
    """시크릿에 붙여 넣을 때 흔히 섞이는 공백·따옴표·'Bot ' 접두어를 제거."""
    t = os.environ.get("DISCORD_TOKEN", "").strip().strip("\"'").strip()
    if t[:4].lower() == "bot ":
        t = t[4:].strip()
    if not t:
        raise TokenError("DISCORD_TOKEN이 비어 있음: 저장소 Settings → Secrets and variables → Actions → "
                         "Repository secrets의 EPILOGUE_DISCORD_TOKEN을 확인해 주세요.")
    return t


def api(method, path, body=None, reason=None):
    headers = {
        "Authorization": "Bot " + bot_token(),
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
            if e.code == 401:
                raise TokenError(f"{method} {path} -> 401: 봇 토큰이 거부됨. 토큰을 재발행했다면 "
                                 "시크릿 EPILOGUE_DISCORD_TOKEN에 새 토큰만(앞뒤 공백·'Bot ' 없이) 넣어 주세요.")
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
    # 여러 반응이 함께 달렸을 때 적용 순서: 길드원 > 용병 > 손님 (설정 emoji_priority로 변경 가능)
    order = cfg.get("emoji_priority") or ["✅", "⚔️", "🎫", "🎟️"]
    rank = {norm(e): i for i, e in enumerate(order)}
    granted = 0
    events = []
    for m in msgs:
        author = m["author"]
        if author.get("bot"):
            continue
        # 운영진이 단 반응을 모두 모은 뒤 우선순위가 가장 높은 하나만 적용.
        # (예전엔 글의 반응 순서대로 처리해서 🎫·⚔️가 같이 달리면 손님↔용병을 매 실행마다 번갈아 바꿨음)
        approved = []
        for r in m.get("reactions", []):
            name = r["emoji"]["name"]
            if norm(name) not in rules:
                continue
            emoji = urllib.parse.quote(name)
            users = api("GET", f"/channels/{ch}/messages/{m['id']}/reactions/{emoji}?limit=100") or []
            approver = next((u for u in users if is_staff(u)), None)
            if approver:
                approved.append((rank.get(norm(name), len(rank)), name, approver))
        if not approved:
            continue  # 운영진이 단 반응이 아님
        target = member(author["id"])
        if not target:
            log(f"건너뜀: {author['id']} 서버에 없음")
            continue
        have = set(target["roles"])
        for _, name, approver in sorted(approved, key=lambda x: x[0]):
            rule = rules[norm(name)]
            if have & set(rule.get("skip_if_has", [])):
                continue
            add = rule["add"]
            remove = [x for x in rule.get("remove", []) if x in have]
            if add in have and not remove:
                break  # 이미 맞는 상태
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
    ch = poll_channel(cfg)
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
        posted = api("POST", f"/channels/{ch}/messages", body)
        if posted:
            st = load_state()
            st["poll_message"] = {"channel_id": ch, "id": posted["id"]}  # 목요일 집계용
            save_state(st)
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


JOB_KEYS = [  # (직업, 닉네임에서 찾을 표기)
    ("비숍", ("비숍", "숍")), ("나로", ("나로", "나이트로드")), ("보마", ("보마", "보우마스터")),
    ("닼나", ("닼나", "닥나", "다크나이트")), ("섀도어", ("섀도", "섀도어", "새도", "쉐도", "셰도")),
    ("팔라딘", ("팔라", "팔라딘")), ("배메", ("배메", "배틀메이지")), ("바이퍼", ("바이퍼",)),
    ("캡틴", ("캡틴",)), ("신궁", ("신궁",)), ("히어로", ("히어로",)),
]
# 필수 직업군: 역할 이름 -> 맡을 수 있는 직업
REQUIRED = [("숍", ("비숍",))] * 3 + [("뻥", ("닼나",)), ("샤프", ("보마",)), ("갠유", ("섀도어", "팔라딘"))]
SLOT_RE = __import__("re").compile(r"([금토일])\s*\(?\s*(\d{1,2})\s*-\s*(\d{1,2})")


def jobs_of(name):
    """서버 닉네임(닉/직업/레벨)에서 직업 목록 추출. '실떡/나로/16n 비숍/14n'처럼 여러 개면 모두."""
    import re
    found = []
    rest = name.split("/", 1)[1] if "/" in name else name  # 첫 칸(캐릭터 이름)은 제외
    for tok in re.split(r"[/,\s()]+", rest):
        for job, keys in JOB_KEYS:
            if any(tok == k or (len(k) > 1 and tok.startswith(k)) for k in keys) and job not in found:
                found.append(job)
    return found


def missing_roles(people):
    """필수 직업군을 사람 1명당 1역할로 최대한 채우고, 못 채운 역할 이름 목록 반환."""
    # 단순 증가 경로 매칭
    match = {}  # person -> role
    def aug(i, seen):
        for p, js in enumerate(people):
            if p in seen or not set(js) & set(REQUIRED[i][1]):
                continue
            seen.add(p)
            if p not in match or aug(match[p], seen):
                match[p] = i
                return True
        return False
    for i in range(len(REQUIRED)):
        aug(i, set())
    filled = set(match.values())
    return [REQUIRED[i][0] for i in range(len(REQUIRED)) if i not in filled]


def find_poll(cfg, ch):
    """채널 최근 글 중 봇이 올린 혼테일 투표(없으면 아무 혼테일 투표)를 찾음."""
    msgs = api("GET", f"/channels/{ch}/messages?limit=50") or []
    polls = [m for m in msgs if m.get("poll") and "혼테일" in m["poll"]["question"].get("text", "")]
    if not polls:
        anyp = sum(1 for m in msgs if m.get("poll"))
        empty = sum(1 for m in msgs if not m.get("content") and not m.get("poll") and not m.get("embeds"))
        print(f"투표 찾기: 최근 글 {len(msgs)}개, 투표 {anyp}개, 내용 빈 글 {empty}개", flush=True)
    return polls[0] if polls else None


def poll_channel(cfg):
    pc = cfg.get("poll", {})
    if pc.get("channel_id"):
        return pc["channel_id"]
    key = pc.get("channel_name", "일정-신청")
    chans = api("GET", f"/guilds/{cfg['guild_id']}/channels") or []
    hit = [c for c in chans if c.get("type") == 0 and key in c.get("name", "")]
    if len(hit) != 1:
        raise RuntimeError(f"투표 채널 '{key}'을(를) {len(hit)}개 찾음. 설정의 poll.channel_id를 지정해 주세요.")
    return hit[0]["id"]


def suggest(cfg):
    """최근 혼테일 투표를 집계해 출발 가능 시간대를 운영진 채널에 제안."""
    import itertools
    sc = cfg.get("suggest", {})
    min_people = int(sc.get("min_people", 11))
    max_missing = int(sc.get("max_missing_required", 2))
    offset = int(sc.get("depart_offset_hours", 1))
    near_gap = int(sc.get("near_gap", 2))  # 카톡 등으로 따로 참여 의사를 밝히는 인원 감안  # 22-24 시간대 -> 23시 출발
    g = cfg["guild_id"]
    saved = load_state().get("poll_message")
    if saved:  # 봇이 올린 투표는 ID로 바로 읽음 (메시지 내용 인텐트 없이도 가능)
        ch = saved["channel_id"]
        m = api("GET", f"/channels/{ch}/messages/{saved['id']}")
    else:
        ch = poll_channel(cfg)
        m = find_poll(cfg, ch)
    if not m or not m.get("poll"):
        raise RuntimeError("최근 혼테일 투표를 찾지 못함. 봇이 올린 투표가 아니면 개발자 포털에서 "
                           "Message Content Intent를 켜야 읽을 수 있습니다.")
    names = {}

    def name_of(u):
        if u["id"] not in names:
            mem = api("GET", f"/guilds/{g}/members/{u['id']}") or {}
            names[u["id"]] = mem.get("nick") or u.get("global_name") or u["username"]
        return names[u["id"]]

    slots = []  # (요일, 시작, 끝, [이름], [사용자 ID])
    for a in m["poll"]["answers"]:
        mt = SLOT_RE.search(a["poll_media"].get("text", ""))
        if not mt:
            continue
        users, after = [], None
        while True:
            q = f"?limit=100" + (f"&after={after}" if after else "")
            page = (api("GET", f"/channels/{ch}/polls/{m['id']}/answers/{a['answer_id']}{q}") or {}).get("users", [])
            users += page
            if len(page) < 100:
                break
            after = page[-1]["id"]
        humans = [u for u in users if not u.get("bot")]
        slots.append((mt.group(1), int(mt.group(2)), int(mt.group(3)),
                      [name_of(u) for u in humans], [u["id"] for u in humans]))

    days = ["금", "토", "일"]
    info = {}
    for d, a, b, ppl, ids in slots:
        miss = missing_roles([jobs_of(n) for n in ppl])
        short = max(min_people - len(ppl), 0)
        ok = short == 0 and len(miss) <= max_missing
        # 1~2명만 더 확인되면 출발 가능한 시간대 (추가 인원이 필수 직업을 채울 수도 있음)
        near = not ok and 0 < short <= near_gap and len(miss) <= max_missing + short
        info[(d, a)] = dict(day=d, start=a, end=b, people=ppl, ids=ids, miss=miss, ok=ok, near=near,
                            short=short, depart=a + offset)

    # 요일별로 가능한 시간대 중 하나 또는 쉼을 골라, 전날 입장 시각 이후 조건을 지키며
    # (진행 요일 수, 필수 부족 적음, 인원 많음) 순으로 가장 좋은 조합을 고름
    choices = [[None] + [v for v in info.values() if v["day"] == d and (v["ok"] or v["near"])] for d in days]
    best, best_key = (None, None, None), None
    for combo in itertools.product(*choices):
        prev, valid = None, True
        for c in combo:
            if c is None:
                prev = None  # 하루 쉬면 쿨타임 제약 없음
                continue
            if prev is not None and c["depart"] < prev:
                valid = False
                break
            prev = c["depart"]
        if not valid:
            continue
        run = [c for c in combo if c]
        key = (sum(c["ok"] for c in run), len(run), -sum(len(c["miss"]) for c in run), sum(len(c["people"]) for c in run))
        if best_key is None or key > best_key:
            best, best_key = combo, key

    q = m["poll"]["question"]["text"]
    lines = [f"🗳️ **주말 혼테일 출발 제안** ({q[q.find('(') + 1:q.find(')')] if '(' in q else ''})",
             f"기준: {min_people}명 이상, 필수(숍3·뻥1·샤프1·갠유1) {max_missing}명까지 부족하면 구인 후 출발, "
             f"전날 입장 시각 이후만 입장 가능, {near_gap}명 이내로 모자라면 ⚠️ 후보", ""]
    for d, c in zip(days, best):
        if c and c["near"]:
            need = f" · 필수 확인 필요: {', '.join(c['miss'])}" if c["miss"] else ""
            lines.append(f"⚠️ **{d} {c['depart']}:00 출발 후보** ({c['start']}-{c['end']} 투표 {len(c['people'])}명) · "
                         f"{c['short']}명 더 확인되면 출발 가능{need}")
            lines.append("　" + ", ".join(n.split("/")[0].strip() for n in c["people"]))
        elif c:
            need = f" · 구인 필요: {', '.join(c['miss'])}" if c["miss"] else " · 필수 충족"
            lines.append(f"✅ **{d} {c['depart']}:00 출발** ({c['start']}-{c['end']} 투표 {len(c['people'])}명){need}")
            lines.append("　" + ", ".join(n.split("/")[0].strip() for n in c["people"]))
        else:
            alts = [v for v in info.values() if v["day"] == d]
            top = max(alts, key=lambda v: len(v["people"]), default=None)
            why = ""
            if top:
                why = f" (최다 {top['start']}-{top['end']} {len(top['people'])}명"
                why += f", 필수 부족 {', '.join(top['miss'])})" if top["miss"] else ")"
                if any(v["ok"] or v["near"] for v in alts):
                    why += " · 전날 입장 시각 때문에 제외"
            lines.append(f"❌ {d} 출발 안 함{why}")
    lines += ["", "시간대별: " + " / ".join(
        f"{v['day']}{v['start']}-{v['end']} {len(v['people'])}명" + (f"(부족 {len(v['miss'])})" if v["miss"] else "")
        for v in info.values() if v["people"])]
    text = "\n".join(lines)
    if DRY:  # 공개 저장소 로그에는 닉네임을 남기지 않음
        print("\n".join(l for l in lines if not l.startswith("　")), flush=True)
    else:
        posted = api("POST", f"/channels/{cfg['report_channel_id']}/messages",
                     {"content": text[:1900], "allowed_mentions": {"parse": []}}) or {}
        save_remind_plan(cfg, best, posted.get("id"))
    log("suggest 완료")


def save_remind_plan(cfg, best, msg_id):
    """출발 제안(✅·⚠️)을 state에 저장해 두고, remind가 출발 3시간 전에 투표자에게 알림."""
    from datetime import datetime, timedelta, timezone
    kst = datetime.now(timezone(timedelta(hours=9)))
    fri = kst.date() + timedelta(days=(4 - kst.weekday()) % 7)
    items = []
    for i, c in enumerate(best):
        if c and c["ids"]:
            items.append({"date": str(fri + timedelta(days=i)), "day": c["day"], "depart": c["depart"],
                          "ids": c["ids"], "done": False})
    st = load_state()
    sent = {(x["date"], x["depart"]) for x in (st.get("remind") or {}).get("items", []) if x.get("done")}
    for x in items:  # 같은 주에 제안을 다시 돌려도 이미 보낸 알림은 반복하지 않음
        x["done"] = (x["date"], x["depart"]) in sent
    st["remind"] = {"suggest_msg": msg_id, "channel_id": cfg["report_channel_id"], "items": items}
    save_state(st)
    log(f"출발 리마인드 예약 {len(items)}건: " + ", ".join(f"{x['date']} {x['depart']}시" for x in items))


def staff_cancelled(cfg, plan):
    """운영진이 출발 제안 글에 ❌ 반응을 달았는지 (그 주 리마인드·출석 반영 취소 신호)."""
    if plan.get("cancelled"):
        return True
    if plan.get("suggest_msg") and staff_x(cfg, plan["channel_id"], plan["suggest_msg"]):
        plan["cancelled"] = True
        return True
    return False


def staff_x(cfg, ch, msg_id):
    """메시지에 운영진 역할을 가진 사람이 ❌ 반응을 달았는지."""
    staff = set(cfg["staff_role_ids"])
    users = api("GET", f"/channels/{ch}/messages/{msg_id}/reactions/{urllib.parse.quote('❌')}?limit=100") or []
    for u in users:
        mem = None if u.get("bot") else api("GET", f"/guilds/{cfg['guild_id']}/members/{u['id']}")
        if mem and staff & set(mem["roles"]):
            return True
    return False


def attendance(cfg):
    """출발 후(기본 1시간) 그 시간대 투표자 중 길드원을 출석 시트에 새 회차로 체크.
    시트 쓰기는 시트에 붙인 Apps Script 웹 앱(SHEET_WEBHOOK)이 함. 손님·용병(길드원 역할 없음)은 제외."""
    from datetime import datetime, timedelta, timezone
    ac = cfg.get("attendance", {})
    url = env_url("SHEET_WEBHOOK")
    if not ac.get("enabled", True) or not url:
        return
    st = load_state()
    plan = st.get("remind") or {}
    kst_tz = timezone(timedelta(hours=9))
    now = datetime.now(kst_tz)
    after = float(ac.get("after_hours", 1))
    todo = []
    for x in plan.get("items", []):
        if x.get("att"):
            continue
        y, mo, d = map(int, x["date"].split("-"))
        depart = datetime(y, mo, d, tzinfo=kst_tz) + timedelta(hours=x["depart"])
        if now >= depart + timedelta(hours=after):
            todo.append(x)
    if not todo:
        return
    if staff_cancelled(cfg, plan):
        log("운영진이 출발 제안에 ❌ → 출석 시트 반영 안 함")
        for x in plan["items"]:
            x["att"] = True
        save_state(st)
        return
    guild_role = ac.get("guild_role_id") or cfg.get("poll", {}).get("mention_role_id")
    alias = ac.get("aliases", {})
    for x in todo:
        if x.get("remind_msg") and staff_x(cfg, x["remind_ch"], x["remind_msg"]):
            log(f"{x['date']}: 운영진이 출발 알림에 ❌ → 그날 출석 반영 안 함")
            x["att"] = True
            save_state(st)
            continue
        names, guests = [], 0
        for uid in x["ids"]:
            mem = api("GET", f"/guilds/{cfg['guild_id']}/members/{uid}")
            if not mem:
                continue
            if guild_role and guild_role not in mem["roles"]:
                guests += 1
                continue
            raw = mem.get("nick") or mem["user"].get("global_name") or mem["user"]["username"]
            nick = raw.split("/")[0].strip()
            names.append(alias.get(nick, nick))
        y, mo, d = map(int, x["date"].split("-"))
        label = f"{mo:02d}/{d:02d}({x['day']})"
        log(f"출석 시트 반영 {label}: 길드원 {len(names)}명, 제외 {guests}명")
        if DRY:
            x["att"] = True
            continue
        req = urllib.request.Request(url, data=json.dumps({"label": label, "names": names}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read() or b"{}")
        except Exception as e:  # 시트 주소에는 비밀 키가 있어 오류 문구에 남기지 않음
            raise RuntimeError(f"출석 시트 연결 실패 ({type(e).__name__})")
        status = res.get("status")
        if status == "ok":
            miss = res.get("unmatched", [])
            text = (f"📒 **출석 시트 반영** {label} {x['depart']}시 출발 → {res.get('round')}회차, "
                    f"{len(res.get('matched', []))}명 체크")
            if guests:
                text += f" (손님·용병 {guests}명 제외)"
            if miss:
                text += f"\n⚠️ 시트에 없는 이름: {', '.join(miss)} → 시트에 추가하고 체크해 주세요"
            text += "\n실제로 안 온 사람은 시트에서 체크를 풀어 주세요."
        elif status == "exists":
            text = f"📒 출석 시트에 {label} 회차가 이미 있어 그대로 두었어요."
        else:
            raise RuntimeError(f"출석 시트 반영 실패: {str(res.get('error', res))[:200]}")
        notify(cfg, text)
        x["att"] = True
        save_state(st)


def resolve_names(cfg, names):
    """시트 이름(본캐) → 서버 닉 '닉/직업/레벨'의 첫 칸이 같은 멤버 ID. 별칭(예지건→예지쌤)은 거꾸로도 찾음."""
    alias = cfg.get("attendance", {}).get("aliases", {})
    back = {}
    for k, v in alias.items():
        back.setdefault(v, []).append(k)
    ids, missing = [], []
    for name in names:
        hit = None
        for q in [name] + back.get(name, []):
            res = api("GET", f"/guilds/{cfg['guild_id']}/members/search?query={urllib.parse.quote(q)}&limit=10") or []
            for m in res:
                raw = m.get("nick") or m["user"].get("global_name") or m["user"]["username"]
                first = raw.split("/")[0].strip()
                if first == q or alias.get(first) == name:
                    hit = m["user"]["id"]
                    break
            if hit:
                break
        if hit and hit not in ids:
            ids.append(hit)
        elif not hit:
            missing.append(name)
    return ids, missing


def remind(cfg):
    """출발 N시간 전(기본 3) 해당 시간대 투표자를 일정-신청 채널에서 멘션.
    운영진이 출발 제안 글에 ❌ 반응을 달면 그 주 리마인드는 모두 취소."""
    from datetime import datetime, timedelta, timezone
    rc = cfg.get("remind", {})
    if not rc.get("enabled", True):
        return
    st = load_state()
    plan = st.get("remind")
    todo = [x for x in (plan or {}).get("items", []) if not x.get("done")]
    if not todo:
        return
    for x in todo:  # 운영진이 이름으로 직접 넣은 일정(봇 투표가 없던 주)은 디스코드 ID로 바꿔 둠
        if x.get("names") and not x.get("ids"):
            x["ids"], missing = resolve_names(cfg, x["names"])
            log(f"{x['date']} 명단 {len(x['names'])}명 중 {len(x['ids'])}명 디스코드 계정 확인"
                + (f", 못 찾음 {len(missing)}명" if missing else ""))
            if missing:
                notify(cfg, f"⚠️ 출발 알림 명단({x['date']}) 중 디스코드에서 못 찾은 이름: "
                            f"{', '.join(missing)} → 이 사람들은 알림 멘션에서 빠져요.")
            x.pop("names")  # 공개 저장소라 닉네임은 ID로 바꾼 뒤 지움
            save_state(st)
    kst_tz = timezone(timedelta(hours=9))
    now = datetime.now(kst_tz)
    before = float(rc.get("hours_before", 3))
    due, changed = [], False
    for x in todo:
        y, mo, d = map(int, x["date"].split("-"))
        depart = datetime(y, mo, d, tzinfo=kst_tz) + timedelta(hours=x["depart"])
        if now >= depart:  # 이미 출발 시각이 지났으면 조용히 넘김
            x["done"], changed = True, True
        elif now >= depart - timedelta(hours=before):
            due.append(x)
    if due and staff_cancelled(cfg, plan):
        log("운영진이 출발 제안에 ❌ → 이번 주 출발 리마인드 취소")
        for x in plan["items"]:
            x["done"] = True
        save_state(st)
        return
    if due:
        ch = rc.get("channel_id") or poll_channel(cfg)
        for x in due:
            ids = x["ids"][:90]
            text = (f"⏰ **오늘({x['day']}) {x['depart']}:00 혼테일 출발 예정** · 출발 {before:g}시간 전 알림\n"
                    + " ".join(f"<@{i}>" for i in ids)
                    + "\n집결 시간과 채널은 출발 안내 채널 공지를 확인해 주세요. "
                      "못 오시면 지금 바로 운영진에게 DM 주세요.")
            log(f"출발 리마인드 -> 채널 {ch}: {x['date']} {x['depart']}시, {len(ids)}명")
            if not DRY:
                sent = api("POST", f"/channels/{ch}/messages",
                           {"content": text[:1990], "allowed_mentions": {"parse": [], "users": ids}}) or {}
                if sent.get("id"):  # 그날만 출발 안 했으면 운영진이 이 알림에 ❌ → 출석 반영 안 함
                    x["remind_msg"], x["remind_ch"] = sent["id"], ch
            x["done"], changed = True, True
    if changed:
        save_state(st)


def env_url(name):
    """시크릿에 붙여 넣은 주소에서 공백·줄바꿈·따옴표를 모두 제거 (주소에는 원래 공백이 없음)."""
    return "".join(os.environ.get(name, "").split()).strip("\"'")


def alert(key, text, every_hours=6):
    """봇 토큰과 무관한 웹훅으로 운영진 채널에 장애 알림 (같은 종류는 6시간에 1번)."""
    url = env_url("ALERT_WEBHOOK")
    if not url:
        return
    st = load_state()
    alerts = st.setdefault("alerts", {})
    if time.time() - alerts.get(key, 0) < every_hours * 3600:
        return
    log(f"웹훅 장애 알림({key})")
    if DRY:
        return
    try:
        req = urllib.request.Request(url, data=json.dumps({
            "content": text[:1900], "allowed_mentions": {"parse": []}}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "epilogue-ops"}, method="POST")
        urllib.request.urlopen(req, timeout=30).close()
    except Exception as e:  # 웹훅 주소는 로그에 남기지 않음
        print(f"웹훅 알림 실패: {type(e).__name__}", flush=True)
        return
    alerts[key] = time.time()
    save_state(st)


def posted_recently(cfg, kind, hours=20):
    """자동 실행 전에 봇이 최근 같은 글을 이미 올렸는지 확인.
    state 저장(git push)이 실패하면 다음 실행(매분)마다 같은 글을 또 올리는 것을 막음."""
    try:
        if kind == "poll":
            ch, hit = poll_channel(cfg), lambda m: bool(m.get("poll"))
        else:
            mark = {"suggest": "**주말 혼테일 출발 제안**", "unpaid": "**분배금 미지급 현황**"}[kind]
            ch, hit = cfg["report_channel_id"], lambda m: mark in (m.get("content") or "")
        me = api("GET", "/users/@me")["id"]
        cutoff = (time.time() - hours * 3600) * 1000
        for m in api("GET", f"/channels/{ch}/messages?limit=50") or []:
            if m["author"]["id"] == me and snow_ms(m["id"]) >= cutoff and hit(m):
                log(f"{kind}: {hours}시간 안에 이미 게시됨 ({m['id']}) → 다시 올리지 않음")
                return True
    except TokenError:
        raise
    except Exception as e:  # 확인 실패 시에는 원래대로 진행
        log(f"{kind}: 중복 확인 실패, 그대로 진행 ({e})")
    return False


def selftest(cfg):
    """시크릿 연결 시험. 출석 시트는 이미 있는 회차 날짜로 보내 'exists'만 확인(시트 변경 없음),
    고장 알림 웹훅은 시험 메시지 1개 전송. 주소는 출력하지 않음."""
    ok = True
    url = env_url("SHEET_WEBHOOK")
    label = cfg.get("attendance", {}).get("test_label", "11/21(토)")
    if not url:
        print("❌ 출석 시트: EPILOGUE_SHEET_WEBHOOK 시크릿 없음"); ok = False
    elif "script.google.com" not in url or "key=" not in url:
        p = urllib.parse.urlsplit(url)
        print("❌ 출석 시트: 주소 형식이 Apps Script 웹 앱(script.google.com/…/exec?key=…)이 아님 "
              f"[호스트 {p.hostname}, /exec로 끝남 {p.path.endswith('/exec')}, key 있음 {'key=' in p.query}]"); ok = False
    else:
        try:
            req = urllib.request.Request(url, data=json.dumps({"label": label, "names": []}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read() or b"{}")
        except Exception as e:
            res = {"status": "error", "error": type(e).__name__}
        if res.get("status") == "exists":
            print(f"✅ 출석 시트: 연결·키 정상 ({label} = {res.get('round')}회차 확인, 시트 변경 없음)")
        else:
            print(f"❌ 출석 시트: {res.get('status')} {str(res.get('error', ''))[:100]}"); ok = False
    hook = env_url("ALERT_WEBHOOK")
    if not hook:
        print("❌ 고장 알림: EPILOGUE_ALERT_WEBHOOK 시크릿 없음"); ok = False
    elif "discord.com/api/webhooks/" not in hook and "discordapp.com/api/webhooks/" not in hook:
        print("❌ 고장 알림: 주소 형식이 디스코드 웹훅이 아님"); ok = False
    else:
        try:
            req = urllib.request.Request(hook, data=json.dumps({
                "content": "🧪 에필로그 봇 고장 알림 연결 시험입니다. 봇이 멈추면 이 채널로 알림이 와요.",
                "allowed_mentions": {"parse": []}}).encode(),
                headers={"Content-Type": "application/json", "User-Agent": "epilogue-ops"}, method="POST")
            urllib.request.urlopen(req, timeout=30).close()
            print("✅ 고장 알림: 시험 메시지 전송 성공")
        except Exception as e:
            print(f"❌ 고장 알림: 전송 실패 ({type(e).__name__})"); ok = False
    if not ok:
        raise SystemExit(1)


def main():
    from datetime import datetime, timezone
    tasks = ("verify", "audit", "unpaid", "poll", "suggest", "remind", "check", "selftest", "auto")
    if len(sys.argv) < 2 or sys.argv[1] not in tasks:
        sys.exit("사용법: python epilogue_bot.py verify|audit|unpaid|poll|suggest|remind|check|auto [config.json]")
    with open(sys.argv[2] if len(sys.argv) > 2 else "config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    task = sys.argv[1]
    errors = []

    def run(name, fn):
        try:
            fn(cfg)
            return True
        except TokenError as e:  # 토큰 문제면 다른 작업도 다 실패하고 로그 채널 전송도 불가
            print(f"::error title=에필로그 봇 토큰 오류::{e}", flush=True)
            alert("token", "🚨 **에필로그 봇 멈춤: 봇 토큰 오류**\n가입 인증·투표·알림이 모두 중지됐어요. "
                           "토큰을 재발행했다면 GitHub 저장소 시크릿 EPILOGUE_DISCORD_TOKEN을 새 토큰으로 바꿔 주세요.")
            sys.exit(1)
        except Exception as e:  # 한 작업이 실패해도 다음 작업은 계속, 오류는 로그 채널에 남김
            e.notified = True
            errors.append(e)
            try:
                notify(cfg, f"⚠️ **에필로그 봇 오류** ({name}): {str(e)[:500]}")
            except Exception:
                pass
            return False

    if task == "check":
        check(cfg)
        return
    if task == "selftest":
        selftest(cfg)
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
    if poll_due and posted_recently(cfg, "poll"):
        poll_due = False
        if not DRY:
            st["poll_last"] = today
            save_state(st)
    if task == "poll" or poll_due:
        if run("poll", poll) and poll_due and not DRY:
            st = load_state()
            st["poll_last"] = today  # 같은 날 중복 게시 방지
            save_state(st)
    # 목요일 17:00 KST(= 08:00 UTC, 투표 마감) 이후 첫 실행 때 출발 시간대 제안 1회 게시
    st = load_state()
    sug_due = (task == "auto" and cfg.get("suggest", {}).get("enabled", True)
               and now.weekday() == 3 and now.hour >= 8 and st.get("suggest_last") != today)
    if sug_due and posted_recently(cfg, "suggest"):
        sug_due = False
        if not DRY:
            st["suggest_last"] = today
            save_state(st)
    if task == "suggest" or sug_due:
        if run("suggest", suggest) and sug_due and not DRY:
            st = load_state()
            st["suggest_last"] = today
            save_state(st)
    st = load_state()
    due = task == "auto" and now.weekday() == 0 and now.hour >= 12 and st.get("unpaid_last") != today
    if due and posted_recently(cfg, "unpaid"):
        due = False
        if not DRY:
            st["unpaid_last"] = today
            save_state(st)
    if task == "unpaid" or due:
        if run("unpaid", unpaid) and due and not DRY:
            st = load_state()
            st["unpaid_last"] = today  # 같은 날 중복 게시 방지 (5분 간격 실행 대비)
            save_state(st)
    if task in ("remind", "auto"):
        run("remind", remind)
        run("attendance", attendance)
    if not errors and not DRY and load_state().get("alerts"):  # 장애 알림 후 정상화되면 한 번 알림
        st = load_state()
        st.pop("alerts", None)
        save_state(st)
        try:
            notify(cfg, "✅ **에필로그 봇 정상화**: 다시 정상 동작합니다.")
        except Exception:
            pass
    if errors:
        raise errors[0]


if __name__ == "__main__":
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except Exception as e:  # 설정 파일 오류 등 작업 밖에서 난 예외 (작업 오류는 이미 로그 채널에 기록됨)
        if not getattr(e, "notified", False):
            alert("crash", f"🚨 **에필로그 봇 실행 오류**: {type(e).__name__}: {str(e)[:300]}")
        raise
