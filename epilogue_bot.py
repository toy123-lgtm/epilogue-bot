#!/usr/bin/env python3
"""에필로그 디스코드 운영 봇 (표준 라이브러리만 사용, 설치 불필요)

사용법: python epilogue_bot.py verify|audit|distribute|unpaid|poll|auto [config.json]
  verify = 가입-인증 글의 운영진 반응(✅/🎫)을 보고 역할 지급
  audit  = 감사 로그에서 수동 역할 변경(길드원/손님)을 찾아 로그 채널에 기록
  distribute = 분배금 포럼 새 글의 멘션 대상자별 체크리스트(반응으로 체크, 전원 완료 시 '완료' 태그) (auto에 포함)
  autoclose = 올라온 지 14일 지난 미지급/일부지급 글을 완료 태그로 바꾸고 안내 (auto에 포함, 6시간마다)
  archive = 분배 완료(전원 ✅) 후 N시간 지난 분배글과 그 글을 만든 소그룹 글을 조용히 보관 (auto에 포함)
  distcheck = 분배금 포럼의 봇 권한·완료 태그 점검 (읽기만 함)
  backfill = 이미 올라와 있는 미지급 글(14일 이내)에도 체크리스트 달기 (1회성)
  unpaid = 분배금 포럼의 미지급 글 목록 게시
  poll   = 일정-신청 채널에 이번 주말(금/토/일) 혼테일 참여 가능 시간 투표 게시
  poll_remind = 투표 마감 전(수 20:00 KST 이후) 투표 글에 답글로 현황·마감 안내 1회 (개인 멘션 없음, auto에 포함)
  suggest= 최근 투표를 집계해 출발 가능 시간대를 운영진 채널에 제안 (목 17:00 KST 자동)
  check  = 투표 채널 권한 점검 (읽기만 함)
  remind = 목요일 제안의 출발 시간대 3시간 전, 그 시간대 투표자에게 일정-신청 채널에서 알림 (auto에 포함)
  auto   = verify + audit + distribute 실행, 월요일 17:00(KST) 이후 첫 실행 때 poll,
           월요일 21:00(KST) 이후 첫 실행 때 unpaid도 실행(각각 하루 1회)
환경변수:
  DISCORD_TOKEN  봇 토큰 (GitHub Secrets에 저장)
  SHEET_WEBHOOK  (선택) 출석 시트 Apps Script 웹 앱 주소(?key=… 포함). 있으면 출발 1시간 뒤 출석 자동 체크
  ALERT_WEBHOOK  (선택) 운영진 채널 웹훅 주소. 토큰 오류 등으로 봇이 멈추면 여기로 알림
  DRY_RUN        기본 true. 'false'일 때만 실제로 역할 지급/메시지 게시/기록 저장
"""
import json
import os
import re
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


API_STATS = {"calls": 0, "wait": 0.0}  # 상시 봇이 단계별 소요를 로그에 남길 때 씀 (호출 수·429 대기 초)


def api(method, path, body=None, reason=None, wait429=True):
    API_STATS["calls"] += 1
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
                if not wait429:  # 스레드 이름 변경처럼 제한이 길 수 있는 호출은 기다리지 않고 포기
                    raise RuntimeError(f"{method} {path} -> 429 요청 제한")
                wait = float(json.loads(payload or b"{}").get("retry_after", 1))
                API_STATS["wait"] += wait + 0.2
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
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)  # 쓰는 도중 꺼지거나 백업이 읽어도 깨진 파일이 남지 않게 통째로 교체


VERIFY_SEEN = {}  # 글 ID → 마지막으로 확인한 반응 (이모지, 개수). 상시 봇 메모리에만 둠
VERIFY_SEEN_AT = [0.0]


def verify(cfg):
    """운영진이 가입-인증 글에 단 반응(✅/🎫/⚔️)을 보고 글쓴이에게 역할 지급."""
    if time.time() - VERIFY_SEEN_AT[0] >= 3600:  # 1시간마다 전체 재확인 (역할을 손으로 바꾼 경우 등 대비)
        VERIFY_SEEN.clear()
        VERIFY_SEEN_AT[0] = time.time()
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
    try:
        for m in msgs:
            author = m["author"]
            if author.get("bot"):
                continue
            # 운영진이 단 반응을 모두 모은 뒤 우선순위가 가장 높은 하나만 적용.
            # (예전엔 글의 반응 순서대로 처리해서 🎫·⚔️가 같이 달리면 손님↔용병을 매 실행마다 번갈아 바꿨음)
            sig = tuple(sorted((norm(r["emoji"]["name"]), r.get("count", 0)) for r in m.get("reactions", [])
                               if norm(r["emoji"]["name"]) in rules))
            if VERIFY_SEEN.get(m["id"]) == sig:
                continue  # 지난번 확인 뒤 반응이 그대로인 글은 다시 조회하지 않음 (1시간마다 전체 재확인)
            VERIFY_SEEN[m["id"]] = sig
            approved = []
            for r in m.get("reactions", []):
                name = r["emoji"]["name"]
                if norm(name) not in rules:
                    continue
                if r.get("me") and r.get("count", 0) <= 1:
                    continue  # 봇이 미리 단 안내 이모지뿐: 사람 반응이 없으니 조회 불필요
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
                    # 가입자 멘션(<@id>)은 상대가 아직 클라이언트에 캐시되지 않으면 '알수없는-사용자'로 보이므로 글자로 표기
                    nick = target.get("nick") or (target.get("user") or {}).get("global_name") or author.get("global_name") or author["username"]
                    events.append(f"{name} **{nick}** (`{author['username']}`) 역할 지급 <@&{add}> · 승인 <@{approver['id']}>")
                for rid in remove:
                    log(f"{author['id']}: 역할 {rid} 회수")
                    if not DRY:
                        api("DELETE", f"/guilds/{g}/members/{author['id']}/roles/{rid}",
                            reason="에필로그 가입 인증 승인")
                break  # 한 글에는 한 가지 반응만 처리
    except BaseException:  # 처리 중 실패한 글은 다음 실행 때 다시 확인
        VERIFY_SEEN.pop(m["id"], None)
        raise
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


LETTERS = [chr(0x1F1E6 + i) for i in range(20)]  # 🇦~🇹: 메시지 하나에 달 수 있는 반응 종류 최대 20개
DIST_FOOTER = ("-# 분배금을 보낸 뒤 그 사람 앞 글자(🇦🇧…) 반응을 누르면 2분 안에 ✅로 바뀌어요. "
               "글쓴이·운영진만 체크되고, 잘못 눌렀으면 반응을 빼면 돼요.")


DIST_FOOTER_BTN = ("-# 분배금을 보낸 뒤 그 사람 버튼을 누르면 바로 ✅로 바뀌어요. "
                   "글쓴이·운영진만 누를 수 있고, 잘못 눌렀으면 한 번 더 누르면 취소돼요.")


def kst_str(ms):
    from datetime import datetime, timedelta, timezone
    t = datetime.fromtimestamp(ms / 1000, timezone(timedelta(hours=9)))
    return f"{t.month}/{t.day} {t.hour:02d}:{t.minute:02d}"


def thread_call(tid, method, path, body=None, **kw):
    """보관(archived)된 포럼 글이면 보관을 풀고 한 번 더 시도."""
    try:
        return api(method, path, body, **kw)
    except RuntimeError as e:
        if "50083" not in str(e):  # 50083 = 보관된 스레드
            raise
        api("PATCH", f"/channels/{tid}", {"archived": False})
        return api(method, path, body, **kw)


def dist_recipients(starter):
    """원글에서 멘션된 사람(봇·글쓴이 제외, 중복 제거). 역할·@everyone 멘션은 대상 아님."""
    out = []
    for u in starter.get("mentions", []):
        if u.get("bot") or u["id"] == starter["author"]["id"] or u["id"] in out:
            continue
        out.append(u["id"])
    return out


def dist_render(rec):
    """체크리스트 메시지 본문 목록 (메시지 하나당 최대 20명)."""
    items = rec["items"]
    done = sum(1 for x in items if x.get("t"))
    total = len(items)
    n = len(rec["msgs"])
    out = []
    for i in range(n):
        head = (f"✅ **분배 완료** ({done}/{total})" if total and done == total
                else f"💰 **분배 현황** ({done}/{total} 완료)")
        if n > 1:
            head += f" · {i + 1}/{n}"
        lines = [head]
        mine = sorted((x for x in items if x["m"] == i), key=lambda x: x["s"])
        for x in mine:
            who = f"**{x['u'][2:]}** (외부)" if x["u"].startswith("x:") else f"<@{x['u']}>"
            mark = f"✅ {who} ({kst_str(x['t'])})" if x.get("t") else f"⬜ {who}"
            lines.append(mark if rec.get("btn") else f"{LETTERS[x['s']]} {mark}")
        if not mine:
            lines.append("(이 메시지의 대상은 원글 수정으로 빠졌어요)")
        if done < total:
            lines += ["", DIST_FOOTER_BTN if rec.get("btn") else DIST_FOOTER]
        out.append("\n".join(lines)[:1990])
    return out


def dist_components(rec, i):
    """버튼 방식 체크리스트의 버튼 줄 (한 줄 5개, 최대 4줄 = 20명)."""
    mine = sorted((x for x in rec["items"] if x["m"] == i), key=lambda x: x["s"])
    rows = []
    for k in range(0, len(mine), 5):
        rows.append({"type": 1, "components": [{
            "type": 2, "custom_id": f"dist:{x['s']}",
            "style": 3 if x.get("t") else 2,
            "label": ((f"✅ {x.get('n') or '?'}") if x.get("t") else f"{x.get('n') or '?'} 보냄")[:80],
        } for x in mine[k:k + 5]]})
    return rows


def dist_body(rec, i, bodies=None):
    body = {"content": (bodies or dist_render(rec))[i], "allowed_mentions": {"parse": []}}
    if rec.get("btn"):
        body["components"] = dist_components(rec, i)
    return body


def dist_names(cfg, rec):
    """버튼에 쓸 서버 닉네임 (아이디/직업/레벨 형식이면 아이디만)."""
    for x in rec["items"]:
        if x.get("n"):
            continue
        if x["u"].startswith("x:"):  # 외부인(디스코드 멤버 아님): 적은 이름 그대로
            x["n"] = x["u"][2:]
            continue
        m = api("GET", f"/guilds/{cfg['guild_id']}/members/{x['u']}") or {}
        u = m.get("user") or {}
        name = m.get("nick") or u.get("global_name") or u.get("username") or "?"
        x["n"] = name.split("/")[0].strip() or name


def dist_finish(cfg, rec, tid, now, forum_cache):
    """전원 체크 여부에 따라 완료 기록과 태그 갱신. 바뀐 게 있으면 True."""
    changed = False
    complete = bool(rec["items"]) and all(x.get("t") for x in rec["items"])
    if complete != bool(rec.get("complete")):
        rec["complete"] = complete
        rec["done_at"] = now if complete else None
        if not complete:
            rec.pop("archived", None)
        changed = True
        log(f"{tid}: 분배 {'완료' if complete else '완료 취소'}")
    if complete != bool(rec.get("tagged")):  # 태그 변경이 실패했으면 다음 실행 때 다시 시도
        if dist_tags(cfg, rec, tid, complete, forum_cache):
            rec["tagged"] = complete
        changed = True
    return changed


def dist_click(cfg, tid, mid, slot, uid, role_ids):
    """체크리스트 버튼 눌림: 기록만 바꾸고 저장 (디스코드 호출 없음 → 바로 화면에 반영할 수 있게).
    (성공 여부, 누른 사람에게만 보일 안내, 누른 메시지의 새 본문)"""
    st = load_state()
    rec = st.get("dist", {}).get("threads", {}).get(tid)
    if not rec or rec.get("off") or not rec.get("items") or mid not in rec.get("msgs", []):
        return False, "이 체크리스트는 이제 추적하지 않아요. 포럼 글 태그를 직접 바꿔 주세요.", None
    if uid != rec["author"] and not set(cfg["staff_role_ids"]) & set(role_ids):
        return False, "글쓴이·운영진만 체크할 수 있어요.", None
    i = rec["msgs"].index(mid)
    x = next((x for x in rec["items"] if x["m"] == i and x["s"] == slot), None)
    if not x:
        return False, "원글 수정으로 대상에서 빠진 사람이에요.", None
    x["t"] = None if x.get("t") else int(time.time() * 1000)
    log(f"{tid}: 버튼 체크 {'완료' if x['t'] else '취소'}")
    import epilogue_usage
    epilogue_usage.add("dist", uid, f"<@{x['u']}> 몫 {'✅ 지급 체크' if x['t'] else '↩️ 체크 취소'} (분배글 <#{tid}>)")
    if DRY:
        return True, None, None
    save_state(st)
    return True, None, dist_body(rec, i)


def dist_after(cfg, tid, mid):
    """버튼 화면을 바꾼 뒤 뒤에서: 같은 글의 다른 체크리스트 메시지(완료 개수) 갱신, 완료 태그 변경."""
    st = load_state()
    rec = st.get("dist", {}).get("threads", {}).get(tid)
    if not rec or DRY:
        return
    bodies = dist_render(rec)
    for j, m in enumerate(rec["msgs"]):
        if m and m != mid:
            thread_call(tid, "PATCH", f"/channels/{tid}/messages/{m}", dist_body(rec, j, bodies))
    if dist_finish(cfg, rec, tid, int(time.time() * 1000), {}):
        save_state(st)


def dist_retarget(cfg, tid, ids):
    """봇이 대신 올린 분배글의 내용을 고쳐 대상(외부인 등)이 바뀌었을 때 체크리스트도 맞춤.
    빠진 사람은 지우고 새 사람은 자리 배정 후 메시지 갱신·추가. 체크한 기록은 남은 사람 그대로."""
    st = load_state()
    rec = st.get("dist", {}).get("threads", {}).get(tid)
    if not rec or rec.get("off"):
        return
    owner = rec.get("owner")
    ids = [u for u in dict.fromkeys(ids) if u != owner]
    if rec.get("new") or rec.get("none"):  # 아직 체크리스트 전: 다음 distribute 때 반영
        rec["ids"] = ids
        if rec.get("none"):
            threads = st["dist"]["threads"]
            threads[tid] = {"forum": rec["forum"], "new": True, "owner": owner, "ids": ids}
        save_state(st)
        return
    have = [x["u"] for x in rec["items"]]
    gone = [x for x in rec["items"] if x["u"] not in ids]
    new = [u for u in ids if u not in have]
    if not gone and not new:
        return
    for x in gone:
        rec["items"].remove(x)
    for u in new:
        dist_place(rec, u)
    if rec.get("btn") and not DRY:
        dist_names(cfg, rec)
    log(f"{tid}: 분배 대상 변경 (추가 {len(new)}, 제외 {len(gone)})")
    if DRY:
        return
    save_state(st)
    bodies = dist_render(rec)
    for i, mid in enumerate(rec["msgs"]):
        if mid:
            thread_call(tid, "PATCH", f"/channels/{tid}/messages/{mid}", dist_body(rec, i, bodies))
        else:
            rec["msgs"][i] = thread_call(tid, "POST", f"/channels/{tid}/messages", dist_body(rec, i, bodies))["id"]
            save_state(st)
    if dist_finish(cfg, rec, tid, int(time.time() * 1000), {}):
        save_state(st)


def dist_toggle(cfg, tid, mid, slot, uid, role_ids):
    """체크리스트 버튼 눌림 처리 (화면 갱신까지 한 번에). (성공 여부, 누른 사람에게만 보일 안내)"""
    ok, note, body = dist_click(cfg, tid, mid, slot, uid, role_ids)
    if ok and body:
        thread_call(tid, "PATCH", f"/channels/{tid}/messages/{mid}", body)
        dist_after(cfg, tid, mid)
    return ok, note


def my_unpaid(uid):
    """/미지급: 누른 사람이 받을(체크 안 된) 분배금과 보낼 분배금 목록."""
    threads = load_state().get("dist", {}).get("threads", {})
    recv, send = [], []
    for tid, rec in sorted(threads.items(), key=lambda kv: int(kv[0])):
        if rec.get("off") or rec.get("complete") or not rec.get("items"):
            continue
        left = [x["u"] for x in rec["items"] if not x.get("t")]
        if uid in left:
            recv.append(f"- <#{tid}> (보낼 사람 <@{rec['author']}>)")
        if rec["author"] == uid and left:
            send.append(f"- <#{tid}>: " + ", ".join(f"<@{u}>" for u in left))
    if not recv and not send:
        return "🟢 지금 남은 분배금이 없어요. (봇이 추적 중인 최근 30일 글 기준)"
    out = []
    if recv:
        out.append(f"📥 **아직 못 받은 분배금** ({len(recv)}건)\n" + "\n".join(recv))
    if send:
        out.append(f"📤 **아직 안 보낸 분배금** ({len(send)}건)\n" + "\n".join(send))
    return "\n\n".join(out)[:1990]


def dist_place(rec, uid):
    """새 대상자에게 글자 자리 배정. 빠진 사람 자리는 재사용하지 않음(남은 반응이 오인되지 않게)."""
    if rec["next"] and rec["next"][-1] < len(LETTERS):
        m = len(rec["next"]) - 1
    else:
        rec["next"].append(0)
        rec["msgs"].append(None)  # 아직 게시 전
        m = len(rec["next"]) - 1
    item = {"u": uid, "m": m, "s": rec["next"][m], "t": None}
    rec["next"][m] += 1
    rec["items"].append(item)
    return item


def dist_tags(cfg, rec, tid, complete, forum_cache):
    """완료되면 포럼 글 태그를 미지급/일부지급 → 완료로, 완료가 풀리면 되돌림."""
    fid = rec["forum"]
    if fid not in forum_cache:
        forum_cache[fid] = api("GET", f"/channels/{fid}") or {}
    tags = forum_cache[fid].get("available_tags", [])
    kws = cfg.get("unpaid_tag_keywords", ["미지급", "일부지급"])
    done_kw = cfg.get("distribute", {}).get("done_tag_keyword", "완료")
    unpaid_ids = [t["id"] for t in tags if any(k in t["name"] for k in kws)]
    done_tag = next((t["id"] for t in tags
                     if done_kw in t["name"] and t["id"] not in unpaid_ids), None)
    if not done_tag:
        log(f"{tid}: 포럼에 '{done_kw}' 태그가 없어 태그 변경 생략")
        return True
    th = api("GET", f"/channels/{tid}")
    if not th:
        return True
    cur = th.get("applied_tags", [])
    if complete:
        removed = [x for x in cur if x in unpaid_ids]
        new = [done_tag] + [x for x in cur if x not in unpaid_ids and x != done_tag]
    else:
        removed = None
        new = [x for x in cur if x != done_tag]
        if unpaid_ids and not set(new) & set(unpaid_ids):
            back = [x for x in rec.get("removed_tags") or [] if x in unpaid_ids]  # 완료 전 태그(일부지급 등) 복구
            exact = next((t["id"] for t in tags if kws[0] in t["name"]), unpaid_ids[0])
            new = (back or [exact]) + new
    new = new[:5]  # 포럼 글 태그는 최대 5개
    if new == cur or not new:  # 태그 필수 포럼에서 빈 태그로 바꾸지 않음
        return True
    log(f"{tid}: 태그 변경 {cur} -> {new}")
    if DRY:
        return True
    try:
        thread_call(tid, "PATCH", f"/channels/{tid}", {"applied_tags": new})
    except RuntimeError as e:
        if " 403 " not in str(e):
            raise
        if not rec.get("tag_warned"):
            rec["tag_warned"] = True
            notify(cfg, f"⚠️ <#{tid}> 분배 완료 태그를 못 바꿨어요. 에필로그 봇 역할에 "
                        "**포스트 관리하기** 권한이 있는지 확인해 주세요. (권한을 켜면 자동으로 다시 시도해요)")
        return False
    if complete:
        rec["removed_tags"] = removed
    rec.pop("tag_warned", None)
    return True


DIST_SEEN = {}  # 글 ID → 마지막 확인 시각 (상시 봇 메모리). 버튼식 글은 button_recheck_min 간격으로만 조회


def distribute(cfg, st=None):
    """분배금 포럼 새 글에 멘션된 사람별 체크리스트를 달고, 글쓴이(또는 운영진)의 반응으로 완료 체크.
    봇이 상시 접속이 아니라 2분마다 실행되므로 버튼 대신 반응(🇦🇧…)을 씀."""
    dc = cfg.get("distribute", {})
    if not dc.get("enabled", True):
        return
    g = cfg["guild_id"]
    forums = set(dc.get("forum_channel_ids") or cfg["forum_channel_ids"])
    staff = set(cfg["staff_role_ids"])
    now = int(time.time() * 1000)
    max_age = float(dc.get("max_age_days", 30)) * 86400000
    recheck = float(dc.get("recheck_hours", 24)) * 3600000
    keep_done = float(dc.get("keep_done_days", 3)) * 86400000
    btn_gap = float(dc.get("button_recheck_min", 10)) * 60

    st = st if st is not None else load_state()
    d = st.setdefault("dist", {})
    changed = False
    if "since" not in d:
        # 기능을 켠 이후 새 글만 대상 (예전 글에 한꺼번에 달지 않음). 미리보기는 최근 하루치로 시험.
        d["since"] = now - (86400000 if DRY else 0)
        changed = True  # 기준 시각을 꼭 저장해야 다음 실행부터 새 글을 잡음
    threads = d.setdefault("threads", {})

    # 오래된 기록 정리
    for tid in list(threads):
        if now - snow_ms(tid) > max_age * 2:
            threads.pop(tid)
            changed = True

    members = {}

    def can_check(u, rec):
        if u.get("bot"):
            return False
        if u["id"] == rec["author"]:
            return True
        if u["id"] not in members:
            members[u["id"]] = api("GET", f"/guilds/{g}/members/{u['id']}")
        m = members[u["id"]]
        return bool(m and staff & set(m["roles"]))

    active = (api("GET", f"/guilds/{g}/threads/active") or {}).get("threads", [])
    for t in active:
        tid = t["id"]
        if t.get("parent_id") in forums and tid not in threads \
                and snow_ms(tid) >= max(d["since"], now - max_age):
            threads[tid] = {"forum": t["parent_id"], "new": True}

    forum_cache = {}
    posted = 0
    me = []

    def existing_checklists(tid):
        """state 저장(git push)이 실패했던 경우 대비: 이 글에 봇이 이미 단 체크리스트를 찾아 재사용."""
        if not me:
            me.append(api("GET", "/users/@me")["id"])
        found = [m for m in api("GET", f"/channels/{tid}/messages?limit=50") or []
                 if m["author"]["id"] == me[0]
                 and (m.get("content") or "").startswith(("💰 **분배 현황**", "✅ **분배 완료**"))]
        return [m["id"] for m in sorted(found, key=lambda m: int(m["id"]))]
    for tid, rec in list(threads.items()):
        if rec.get("off"):
            continue
        age = now - snow_ms(tid)
        if rec.get("new") or rec.get("none"):
            if rec.get("none") and age > recheck:
                threads[tid] = {"off": True}  # 멘션 없는 글: 하루 지나면 더 안 봄
                changed = True
                continue
        elif rec.get("complete") and now - rec.get("done_at", now) > keep_done:
            threads[tid] = {"off": True}
            changed = True
            continue
        elif age > max_age:
            threads[tid] = {"off": True}  # 오래 미완료면 주간 미지급 알림에 맡김
            changed = True
            continue

        if rec.get("btn") and not (rec.get("new") or rec.get("none")) and not rec.get("err_warned") \
                and time.time() - DIST_SEEN.get(tid, 0) < btn_gap:
            continue  # 버튼식 체크리스트는 누를 때 바로 반영되므로 원글 수정·삭제 확인만 가끔
        DIST_SEEN[tid] = time.time()
        try:
            starter = api("GET", f"/channels/{tid}/messages/{tid}")
            if not starter or (starter["author"].get("bot") and not rec.get("owner")):
                threads[tid] = {"off": True}  # 원글 삭제 또는 봇 글 (입장 카드에서 봇이 대신 올린 글은 owner로 추적)
                changed = True
                continue
            edited = starter.get("edited_timestamp")

            if rec.get("new") or rec.get("none"):
                if rec.get("none") and edited == rec.get("edited"):
                    continue
                owner = rec.get("owner")
                ids = [u for u in rec.get("ids") or [] if u != owner] if owner else dist_recipients(starter)
                if not ids:
                    threads[tid] = {"forum": rec["forum"], "none": True, "edited": edited}
                    changed = True
                    continue
                rec = threads[tid] = {"forum": rec["forum"], "author": owner or starter["author"]["id"],
                                      "edited": edited, "msgs": [], "next": [], "items": [],
                                      "counts": {}}
                if owner:
                    rec["owner"] = owner
                if dc.get("buttons"):
                    rec["btn"] = True
                for uid in ids:
                    dist_place(rec, uid)
                for i, mid in enumerate(existing_checklists(tid)[:len(rec["msgs"])]):
                    rec["msgs"][i] = mid
                    log(f"{tid}: 이미 게시된 체크리스트 {mid} 재사용")
                changed = True
            elif edited != rec.get("edited") and not rec.get("owner"):
                ids = dist_recipients(starter)
                have = [x["u"] for x in rec["items"]]
                gone = [x for x in rec["items"] if x["u"] not in ids]
                for x in gone:  # 빠진 사람: 봇 반응도 제거
                    rec["items"].remove(x)
                    mid = rec["msgs"][x["m"]]
                    if mid and not DRY and not rec.get("btn"):
                        try:
                            thread_call(tid, "DELETE", f"/channels/{tid}/messages/{mid}/reactions/"
                                        f"{urllib.parse.quote(LETTERS[x['s']])}/@me")
                        except RuntimeError as e:
                            log(f"{tid}: 반응 제거 실패 ({e})")
                for uid in ids:
                    if uid not in have:
                        dist_place(rec, uid)
                rec["edited"] = edited
                changed = True
                log(f"{tid}: 원글 수정 반영 (추가 {len([u for u in ids if u not in have])}, 제외 {len(gone)})")

            # 새로 필요한 체크리스트 메시지 게시
            if rec.get("btn"):
                dist_names(cfg, rec)
            bodies = dist_render(rec)
            for i, mid in enumerate(rec["msgs"]):
                if mid:
                    continue
                slots = sorted(x["s"] for x in rec["items"] if x["m"] == i)
                log(f"{tid}: 분배 체크리스트 게시 ({len(slots)}명)")
                if DRY:
                    rec["msgs"][i] = f"dry{i}"
                    continue
                msg = thread_call(tid, "POST", f"/channels/{tid}/messages", dist_body(rec, i, bodies))
                rec["msgs"][i] = msg["id"]
                posted += 1
                save_state(st)  # 반응 다는 중 실패해도 같은 글을 또 올리지 않게 먼저 저장
                for s in (() if rec.get("btn") else slots):
                    thread_call(tid, "PUT", f"/channels/{tid}/messages/{msg['id']}/reactions/"
                                f"{urllib.parse.quote(LETTERS[s])}/@me")
                    rec["counts"][f"{i}:{s}"] = 1  # 봇 반응 1개 = 아직 아무도 안 누름 (조회 생략용)
                    time.sleep(0.3)
            if DRY and any(str(m).startswith("dry") for m in rec["msgs"]):
                for b in bodies:
                    log(f"{tid} 미리보기:\n{b}")
                continue

            # 반응 확인 → 체크 상태 갱신
            contents = {}
            for i, mid in enumerate(rec["msgs"]):
                msg = api("GET", f"/channels/{tid}/messages/{mid}")
                if not msg:  # 운영진이 체크리스트를 지우면 그 글은 추적 중단
                    log(f"{tid}: 체크리스트 메시지가 삭제됨 → 추적 중단")
                    threads[tid] = {"off": True}
                    changed = True
                    break
                contents[i] = msg.get("content")
                counts = {r["emoji"]["name"]: r["count"] for r in msg.get("reactions", [])}
                for x in (x for x in rec["items"] if x["m"] == i and not rec.get("btn")):
                    em = LETTERS[x["s"]]
                    key = f"{i}:{x['s']}"
                    c = counts.get(em, 0)
                    if c == 0 and not DRY:  # 누가 반응을 전부 지웠으면 봇 반응 다시 달기
                        try:
                            thread_call(tid, "PUT", f"/channels/{tid}/messages/{mid}/reactions/"
                                        f"{urllib.parse.quote(em)}/@me")
                        except RuntimeError as e:
                            log(f"{tid}: 반응 다시 달기 실패 ({e})")
                    # 개수가 그대로면 다시 조회하지 않음. 단 체크 안 된 글자에 다른 사람 반응이 있으면
                    # (누가 빼고 글쓴이가 누르는 식으로 개수가 같아질 수 있어) 매번 다시 확인
                    if rec["counts"].get(key) == c and not (c >= 2 and not x.get("t")):
                        continue
                    users = api("GET", f"/channels/{tid}/messages/{mid}/reactions/"
                                f"{urllib.parse.quote(em)}?limit=100") or []
                    ok = any(can_check(u, rec) for u in users)
                    if ok and not x.get("t"):
                        x["t"] = now
                    elif not ok and x.get("t"):
                        x["t"] = None
                    rec["counts"][key] = c
                    changed = True
                if threads[tid].get("off"):
                    break
            if threads[tid].get("off"):
                continue

            # 본문 갱신
            bodies = dist_render(rec)
            for i, mid in enumerate(rec["msgs"]):
                if contents.get(i) == bodies[i]:
                    continue
                log(f"{tid}: 체크리스트 갱신 {i + 1}/{len(bodies)}")
                if not DRY:
                    thread_call(tid, "PATCH", f"/channels/{tid}/messages/{mid}", dist_body(rec, i, bodies))

            if dist_finish(cfg, rec, tid, now, forum_cache):
                changed = True
            if rec.pop("err_warned", None):
                changed = True
        except TokenError:
            raise
        except Exception as e:  # 한 글이 실패해도 다른 글은 계속 (같은 글 오류 알림은 1번만)
            log(f"{tid}: 분배 체크리스트 처리 실패 ({e})")
            if not rec.get("err_warned"):
                rec["err_warned"] = True
                changed = True
                try:
                    notify(cfg, f"⚠️ <#{tid}> 분배 체크리스트 처리 실패: {str(e)[:300]}")
                except Exception:
                    pass
    if changed:
        save_state(st)
    log(f"distribute 완료: 새 체크리스트 {posted}개, 추적 중 "
        f"{sum(1 for r in threads.values() if r.get('items') and not r.get('off'))}개")


def channel_perms(g, ch, roles, me, member):
    """봇의 채널 실효 권한 (서버 역할 + 채널 덮어쓰기). 관리자면 전부 허용."""
    perms = int(roles[g]["permissions"])
    for rid in member["roles"]:
        perms |= int(roles[rid]["permissions"])
    if perms & (1 << 3):
        return -1
    ow = {o["id"]: o for o in ch.get("permission_overwrites", [])}
    if g in ow:
        perms = (perms & ~int(ow[g]["deny"])) | int(ow[g]["allow"])
    a = d = 0
    for rid in member["roles"]:
        if rid in ow:
            a |= int(ow[rid]["allow"])
            d |= int(ow[rid]["deny"])
    perms = (perms & ~d) | a
    if me in ow:
        perms = (perms & ~int(ow[me]["deny"])) | int(ow[me]["allow"])
    return perms


def distcheck(cfg):
    """분배금 포럼마다 봇 권한과 완료 태그를 점검 (읽기만 함)."""
    g = cfg["guild_id"]
    roles = {r["id"]: r for r in api("GET", f"/guilds/{g}/roles") or []}
    me = api("GET", "/users/@me")["id"]
    member = api("GET", f"/guilds/{g}/members/{me}")
    ac = cfg.get("distribute", {})
    kws = cfg["unpaid_tag_keywords"]
    done_kw = ac.get("done_tag_keyword", "완료")
    need = (("채널 보기", 10), ("메시지 기록 보기", 16), ("포스트에서 메시지 보내기", 38),
            ("반응 추가하기", 6), ("포스트 관리하기", 34))
    ok = True
    for fid in ac.get("forum_channel_ids") or cfg["forum_channel_ids"]:
        ch = api("GET", f"/channels/{fid}")
        if not ch:
            print(f"❌ {fid}: 채널을 볼 수 없음"); ok = False
            continue
        p = channel_perms(g, ch, roles, me, member)
        miss = [n for n, b in need if p != -1 and not p & (1 << b)]
        tags = [t["name"] for t in ch.get("available_tags", [])]
        done = [t for t in tags if done_kw in t and not any(k in t for k in kws)]
        print(f"{'✅' if not miss and done else '❌'} {ch['name']}: "
              + ("관리자 권한" if p == -1 else ("권한 정상" if not miss else "없는 권한 " + ", ".join(miss)))
              + f" / 태그 {tags} / 완료 태그 {done or '없음'}", flush=True)
        ok = ok and not miss and bool(done)
    if not ok:
        raise SystemExit(1)


def backfill(cfg):
    """이미 올라와 있는 미지급/일부지급 글(자동 완료 기준일 이내)에 체크리스트를 달도록 등록한 뒤 distribute 실행."""
    g = cfg["guild_id"]
    ac = cfg.get("distribute", {})
    kws = cfg["unpaid_tag_keywords"]
    days = float(ac.get("auto_complete_days", 14)) or 30
    now = time.time() * 1000
    st = load_state()
    threads = st.setdefault("dist", {}).setdefault("threads", {})
    active = (api("GET", f"/guilds/{g}/threads/active") or {}).get("threads", [])
    added = 0
    for fid in ac.get("forum_channel_ids") or cfg["forum_channel_ids"]:
        forum = api("GET", f"/channels/{fid}")
        if not forum:
            continue
        unpaid_ids = {t["id"] for t in forum.get("available_tags", []) if any(k in t["name"] for k in kws)}
        cand = [t for t in active if t.get("parent_id") == fid]
        cand += (api("GET", f"/channels/{fid}/threads/archived/public?limit=100") or {}).get("threads", [])
        for t in cand:
            if t["id"] in threads or not unpaid_ids & set(t.get("applied_tags", [])):
                continue
            if now - snow_ms(t["id"]) >= days * 86400000:
                continue  # 오래된 글은 자동 완료 대상
            threads[t["id"]] = {"forum": fid, "new": True}
            added += 1
    log(f"backfill: 기존 미지급 글 {added}건 등록")
    save_state(st)
    distribute(cfg, st)  # 미리보기에선 저장이 안 되므로 등록한 state를 그대로 넘김


def autoclose(cfg, force=False):
    """올라온 지 N일(기본 14) 지난 미지급/일부지급 글을 '완료' 태그로 바꾸고 안내 메시지를 남김.
    한 번 자동 완료한 글은 기록해 두어, 누가 다시 미지급으로 바꾸면 그대로 둠. 6시간에 1번만 확인."""
    ac = cfg.get("distribute", {})
    days = float(ac.get("auto_complete_days", 14))
    if not days:
        return
    st = load_state()
    d = st.setdefault("dist", {})
    now = time.time()
    if not force and now - d.get("autoclose_at", 0) < float(ac.get("auto_complete_every_hours", 6)) * 3600:
        return
    g = cfg["guild_id"]
    kws = cfg["unpaid_tag_keywords"]
    done_kw = ac.get("done_tag_keyword", "완료")
    closed = d.setdefault("auto_closed", [])
    limit = int(ac.get("auto_complete_per_run", 10))  # 한 번에 너무 많이 올리지 않게
    active = (api("GET", f"/guilds/{g}/threads/active") or {}).get("threads", [])
    events, failed = [], 0
    for fid in ac.get("forum_channel_ids") or cfg["forum_channel_ids"]:
        forum = api("GET", f"/channels/{fid}")
        if not forum:
            continue
        tags = forum.get("available_tags", [])
        unpaid_ids = {t["id"] for t in tags if any(k in t["name"] for k in kws)}
        done_tag = next((t["id"] for t in tags if done_kw in t["name"] and t["id"] not in unpaid_ids), None)
        threads = [t for t in active if t.get("parent_id") == fid]
        threads += (api("GET", f"/channels/{fid}/threads/archived/public?limit=100") or {}).get("threads", [])
        for t in threads:
            tid = t["id"]
            if tid in closed or not unpaid_ids & set(t.get("applied_tags", [])):
                continue
            age = (now * 1000 - snow_ms(tid)) / 86400000
            if age < days:
                continue
            if not done_tag:
                log(f"{forum['name']}: '{done_kw}' 태그가 없어 자동 완료 생략")
                break
            if len(events) + failed >= limit:
                break
            if t.get("thread_metadata", {}).get("locked"):
                continue
            new = [done_tag] + [x for x in t.get("applied_tags", []) if x not in unpaid_ids and x != done_tag]
            log(f"{tid}: {age:.0f}일 지난 미지급 글 → 자동 완료")
            if DRY:
                events.append(tid)
                continue
            try:
                thread_call(tid, "PATCH", f"/channels/{tid}", {"applied_tags": new[:5]})
                thread_call(tid, "POST", f"/channels/{tid}/messages", {
                    "content": f"⏰ 글이 올라온 지 {days:g}일이 지나 **자동으로 완료** 처리했어요. "
                               "아직 못 받은 분이 있으면 태그를 다시 미지급으로 바꿔 주세요 (다시 자동 완료하지 않아요).",
                    "allowed_mentions": {"parse": []}})
            except RuntimeError as e:
                failed += 1
                log(f"{tid}: 자동 완료 실패 ({e})")
                continue
            closed.append(tid)
            events.append(tid)
            if tid in d.get("threads", {}):  # 체크리스트를 추적 중이던 글이면 추적 종료
                d["threads"][tid] = {"off": True}
    # 너무 오래된 기록 정리 (보관 글 목록 조회 범위를 넘어선 글)
    d["auto_closed"] = [x for x in closed if now * 1000 - snow_ms(x) < 180 * 86400000]
    if failed and not d.get("autoclose_warned"):
        d["autoclose_warned"] = True
        # state 저장이 실패해 기록이 사라져도 같은 경고는 하루 1번만 (채널에 최근 경고가 있으면 생략)
        if DRY or not posted_recently(cfg, "autoclose_warn", hours=24):
            notify(cfg, f"⚠️ 오래된 미지급 글 {failed}건을 자동 완료하지 못했어요. 에필로그 봇에 분배금 포럼의 "
                        "**포스트 관리하기** 권한이 있는지 확인해 주세요.")
    elif not failed:
        d.pop("autoclose_warned", None)
    if len(events) + failed < limit:  # 다 처리했을 때만 6시간 쉼 (남았으면 다음 실행에 이어서)
        d["autoclose_at"] = now
    log(f"autoclose 완료: {len(events)}건 자동 완료")
    if events and not DRY:
        notify(cfg, f"⏰ **오래된 미지급 글 자동 완료** ({days:g}일 경과, {len(events)}건)\n"
                    + "\n".join(f"- <#{x}>" for x in events))
    save_state(st)


def archive_done(cfg):
    """분배가 끝난 글(전원 ✅ 후 N시간)과, 그 글을 만든 소그룹-대화 글을 보관(archived) 처리.
    조용히 보관만 함(메시지·알림 없음). 누가 글에 새로 쓰면 디스코드가 자동으로 보관을 풀어 줌.
    소그룹 글은 거기서 만든 분배글이 전부 끝났을 때만. 완료가 취소되면 다시 보관하지 않음."""
    hours = float(cfg.get("distribute", {}).get("archive_done_hours", 0))
    if not hours:
        return
    st = load_state()
    d = st.setdefault("dist", {})
    d.setdefault("archived_src", [])
    recs = d.get("threads", {})
    now = int(time.time() * 1000)
    ready = {tid for tid, r in recs.items()
             if r.get("complete") and r.get("done_at") and now - r["done_at"] >= hours * 3600000}
    src = {}  # 소그룹 글 -> 거기서 만든 분배글들
    for p in (st.get("raid", {}).get("parties") or {}).values():
        if p.get("src") and p.get("post"):
            src.setdefault(p["src"], set()).add(p["post"])
    for tid, x in (st.get("xdist") or {}).items():
        if x.get("src"):
            src.setdefault(x["src"], set()).add(tid)
    if now - d.get("archive_fail_at", 0) < 3600000:  # 실패(권한 등) 뒤에는 1시간 쉬고 다시 시도
        return
    todo = [t for t in ready if not recs[t].get("archived")]
    todo += [s for s, tids in src.items() if tids <= ready and s not in d["archived_src"]]
    if not todo:
        return
    done, failed = 0, 0
    for tid in todo[:int(cfg.get("distribute", {}).get("archive_per_run", 10))]:
        log(f"{tid}: 분배 끝난 글 보관")
        try:
            if not DRY:
                th = api("GET", f"/channels/{tid}")
                if th and not (th.get("thread_metadata") or {}).get("archived"):
                    api("PATCH", f"/channels/{tid}", {"archived": True})
        except RuntimeError as e:
            failed += 1
            d["archive_fail_at"] = now
            log(f"{tid}: 보관 실패 ({str(e)[:100]})")
            if " 403 " in str(e) and not d.get("archive_warned"):
                d["archive_warned"] = True
                notify(cfg, "⚠️ 분배가 끝난 글을 보관하지 못했어요. 에필로그 봇 역할에 해당 포럼의 "
                            "**포스트 관리하기** 권한이 있는지 확인해 주세요.")
            continue
        done += 1
        if tid in recs:
            recs[tid]["archived"] = True
        else:
            d["archived_src"].append(tid)
    d["archived_src"] = d["archived_src"][-300:]
    if not failed:
        d.pop("archive_warned", None)
        d.pop("archive_fail_at", None)
    log(f"archive 완료: {done}건 보관")
    save_state(st)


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


def chan_key(s):
    """채널 이름 비교용: 이모지·공백·하이픈·밑줄·기호를 모두 없애고 소문자로 (글자·숫자만 남김)."""
    return "".join(ch for ch in (s or "") if ch.isalnum()).lower()


POLL_REMIND_MARK = "⏰ **투표 마감 안내**"


def poll_channel(cfg):
    pc = cfg.get("poll", {})
    if pc.get("channel_id"):
        return str(pc["channel_id"])
    key = pc.get("channel_name", "일정-신청")
    k = chan_key(key)
    chans = api("GET", f"/guilds/{cfg['guild_id']}/channels") or []
    texts = [c for c in chans if c.get("type") in (0, 5)]  # 일반·공지 채널
    exact = [c for c in texts if chan_key(c.get("name")) == k]
    hit = exact or [c for c in texts if k and k in chan_key(c.get("name"))]
    if len(hit) != 1:
        names = ", ".join(f"{c['name']}({c['id']})" for c in hit)
        raise RuntimeError(f"투표 채널 '{key}'을(를) {len(hit)}개 찾음: {names}. 설정의 poll.channel_id를 지정해 주세요.")
    return hit[0]["id"]


def poll_remind(cfg):
    """투표 마감 전에 투표 글에 답글로 참여 현황(투표한 사람 수)과 마감 시각을 안내.
    미응답자 개별 호명은 하지 않고(압박 방지) 길드원 역할만 1회 멘션, 같은 투표에는 한 번만 올림."""
    from datetime import datetime, timezone
    rc = cfg.get("poll_remind", {})
    saved = load_state().get("poll_message")
    if not saved:
        log("poll_remind: 봇이 올린 투표 기록이 없어 건너뜀")
        return
    ch, mid = saved["channel_id"], saved["id"]
    if load_state().get("poll_remind_for") == mid:
        log("poll_remind: 이 투표에는 이미 안내함")
        return
    m = api("GET", f"/channels/{ch}/messages/{mid}")
    poll_obj = (m or {}).get("poll")
    if not poll_obj:
        log("poll_remind: 투표 글을 찾지 못해 건너뜀")
        return
    exp = poll_obj.get("expiry")
    exp_dt = datetime.fromisoformat(exp.replace("Z", "+00:00")) if exp else None
    if exp_dt and exp_dt <= datetime.now(timezone.utc):
        log("poll_remind: 투표가 이미 마감돼 건너뜀")
        return
    voters = set()
    for a in poll_obj.get("answers", []):
        after = None
        while True:
            q = "?limit=100" + (f"&after={after}" if after else "")
            page = (api("GET", f"/channels/{ch}/polls/{mid}/answers/{a['answer_id']}{q}") or {}).get("users", [])
            voters.update(u["id"] for u in page if not u.get("bot"))
            if len(page) < 100:
                break
            after = page[-1]["id"]
    when = ""
    if exp_dt:
        from datetime import timedelta
        k = exp_dt.astimezone(timezone(timedelta(hours=9)))
        when = f"{'월화수목금토일'[k.weekday()]}요일 {k.hour}시"
    text = (f"{POLL_REMIND_MARK} 이번 주말 혼테일 투표가 {when + '에 ' if when else ''}마감돼요. "
            f"지금 {len(voters)}명이 골랐어요. 아직이라면 위 투표에서 가능한 시간대를 골라 주세요. "
            f"(불참이면 '불참'을 골라도 되고, 안 골라도 괜찮아요)")
    allowed = {"parse": []}
    role = cfg.get("poll", {}).get("mention_role_id")
    if rc.get("mention_role", True) and role:  # 월요일 투표와 같은 길드원 역할 1회 멘션 (개인 호명 없음)
        text = f"<@&{role}> " + text
        allowed["roles"] = [role]
    body = {"content": text, "allowed_mentions": allowed,
            "message_reference": {"message_id": mid, "channel_id": ch, "fail_if_not_exists": False}}
    log(f"poll_remind: 투표 {len(voters)}명 -> 채널 {ch}")
    if not DRY:
        api("POST", f"/channels/{ch}/messages", body)
        st = load_state()
        st["poll_remind_for"] = mid
        save_state(st)
    log("poll_remind 완료")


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
    for x in todo:
        if x.get("remind_msg") and staff_x(cfg, x["remind_ch"], x["remind_msg"]):
            log(f"{x['date']}: 운영진이 출발 알림에 ❌ → 그날 출석 반영 안 함")
            x["att"] = True
            save_state(st)
            continue
        names, guests = att_names(cfg, x["ids"])
        y, mo, d = map(int, x["date"].split("-"))
        label = f"{mo:02d}/{d:02d}({x['day']})"
        log(f"출석 시트 반영 {label}: 길드원 {len(names)}명, 제외 {guests}명")
        if DRY:
            x["att"] = True
            continue
        res = sheet_post(url, label, names)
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


def att_map(cfg, ids):
    """디스코드 ID → 출석 시트 이름 (길드원만, 손님·용병 제외). {이름: ID}"""
    ac = cfg.get("attendance", {})
    guild_role = ac.get("guild_role_id") or cfg.get("poll", {}).get("mention_role_id")
    alias = ac.get("aliases", {})
    out = {}
    for uid in ids:
        mem = api("GET", f"/guilds/{cfg['guild_id']}/members/{uid}")
        if not mem or (guild_role and guild_role not in mem["roles"]):
            continue
        raw = mem.get("nick") or mem["user"].get("global_name") or mem["user"]["username"]
        nick = raw.split("/")[0].strip()
        out[alias.get(nick, nick)] = str(uid)
    return out


# ---------- 혼테일 출발 알림의 [✅ 이 멤버로 확정] ----------

def hc_buttons(x):
    return [{"type": 1, "components": [{"type": 2, "style": 3, "custom_id": f"hc:ok:{x['date']}",
                                        "label": "이 멤버로 확정", "emoji": {"name": "✅"}}]}]


def hc_label(x):
    y, mo, d = map(int, x["date"].split("-"))
    return f"{mo:02d}/{d:02d}({x['day']})"


def hc_item(date):
    st = load_state()
    for x in (st.get("remind") or {}).get("items", []):
        if x.get("date") == date:
            return st, x
    return st, None


def hc_prefill(date):
    """입력창에 미리 채울 명단: 지난 확정 명단, 없으면 투표자 중 길드원. (제목, 줄바꿈 명단)"""
    _, x = hc_item(date)
    if not x:
        return None, ""
    names = x.get("confirmed_names") or list((x.get("att_map") or {}).keys())
    return f"{hc_label(x)} {x['depart']}시 확정 명단", "\n".join(names)


def hc_confirm(cfg, date, uid, roles, text, ch=None):
    """확정 입력창 제출: 그 날짜 회차를 이 명단으로 시트에 덮어쓰고, 새로 확정된 사람에게만 멘션 한 번.
    이후 출발 1시간 뒤 자동 반영(투표자 기준)은 이 날짜를 건드리지 않음. 운영진만. 반환: 누른 사람에게만 보일 안내."""
    if not set(cfg.get("staff_role_ids") or []) & set(roles or []):
        return "운영진만 확정할 수 있어요."
    st, x = hc_item(date)
    if not x:
        return "지난 일정이라 확정할 수 없어요."
    names = list(dict.fromkeys(n.strip() for n in re.split(r"[\n,]+", text or "") if n.strip()))
    if not names:
        return "명단이 비어 있어요."
    label = hc_label(x)
    url = env_url("SHEET_WEBHOOK")
    if not url:
        return "출석 시트 연결(SHEET_WEBHOOK)이 설정돼 있지 않아요."
    if DRY:
        return f"(시험 모드) {label} {len(names)}명으로 확정할 거예요."
    res = sheet_post(url, label, names, mode="replace")
    if res.get("status") == "exists":
        return ("시트 스크립트가 옛 버전이라 덮어쓰지 못했어요. 출석 시트의 Apps Script를 새 버전으로 바꾸고 "
                "배포 관리에서 새 버전으로 배포해 주세요.")
    if res.get("status") != "ok":
        return f"출석 시트 반영 실패: {str(res.get('error', res))[:150]}"
    known = x.get("att_map") or {}
    ids = [known[n] for n in names if n in known]
    rest = [n for n in names if n not in known]
    if rest:
        more, _ = resolve_names(cfg, rest)
        ids += [i for i in more if i not in ids]
    prev = set(x.get("confirmed_ids") or [])
    new = [i for i in ids if i not in prev and i != str(uid)][:90]
    x.update(confirmed=True, att=True, confirmed_names=names, confirmed_ids=ids)  # att: 자동 반영이 덮어쓰지 않게
    save_state(st)
    ch = ch or x.get("remind_ch")
    if new and ch:
        head = (f"✅ <@{uid}>님이 {label} {x['depart']}시 혼테일 인원을 확정했어요 ({len(names)}명)" if not prev
                else f"✅ {label} 혼테일 확정 인원에 추가됐어요")
        try:
            api("POST", f"/channels/{ch}/messages", {"content": head + "\n" + " ".join(f"<@{i}>" for i in new),
                                                      "allowed_mentions": {"parse": [], "users": new}})
        except RuntimeError as e:
            log(f"확정 멘션 실패 ({str(e)[:80]})")
    miss = res.get("unmatched") or []
    verb = "다시 맞췄어요" if res.get("replaced") else "새로 체크했어요"
    out = f"📒 출석 시트 {label} {res.get('round')}회차를 {len(res.get('matched') or [])}명으로 {verb}."
    if miss:
        out += f"\n⚠️ 시트에 없는 이름: {', '.join(miss)} → 시트에 추가하고 체크해 주세요"
    notify(cfg, out + f" (혼테일 확정 <@{uid}>)")
    return out + (f"\n멘션 {len(new)}명" if new else "\n새로 부를 사람이 없어 멘션은 안 보냈어요.")


def att_names(cfg, ids):
    """디스코드 ID → 출석 시트 이름(서버 닉 '닉/직업/레벨'의 첫 칸, 별칭 적용). 길드원 역할 없는 손님·용병은 셈만.
    반환: (이름 목록, 제외 인원)"""
    ac = cfg.get("attendance", {})
    guild_role = ac.get("guild_role_id") or cfg.get("poll", {}).get("mention_role_id")
    alias = ac.get("aliases", {})
    names, guests = [], 0
    for uid in ids:
        mem = api("GET", f"/guilds/{cfg['guild_id']}/members/{uid}")
        if not mem:
            continue
        if guild_role and guild_role not in mem["roles"]:
            guests += 1
            continue
        raw = mem.get("nick") or mem["user"].get("global_name") or mem["user"]["username"]
        nick = raw.split("/")[0].strip()
        names.append(alias.get(nick, nick))
    return names, guests


def sheet_post(url, label, names, mode=None):
    """출석 시트 웹 앱에 회차 반영 요청. mode='replace'면 같은 날짜 회차의 체크를 이 명단으로 덮어씀
    (시트 스크립트가 replace를 모르는 옛 버전이면 exists가 돌아옴)."""
    body = {"label": label, "names": names}
    if mode:
        body["mode"] = mode
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except Exception as e:  # 시트 주소에는 비밀 키가 있어 오류 문구에 남기지 않음
        raise RuntimeError(f"출석 시트 연결 실패 ({type(e).__name__})")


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
                try:  # [✅ 이 멤버로 확정] 입력창에 미리 채울 시트 이름 (입력창은 3초 안에 떠야 해서 미리 계산)
                    x["att_map"] = att_map(cfg, x["ids"])
                except RuntimeError as e:
                    log(f"확정 명단 미리 채우기 실패 ({str(e)[:80]})")
                sent = api("POST", f"/channels/{ch}/messages",
                           {"content": text[:1990], "allowed_mentions": {"parse": [], "users": ids},
                            "components": hc_buttons(x)}) or {}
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
        elif kind == "poll_remind":
            ch, hit = poll_channel(cfg), lambda m: POLL_REMIND_MARK in (m.get("content") or "")
        else:
            mark = {"suggest": "**주말 혼테일 출발 제안**", "unpaid": "**분배금 미지급 현황**",
                    "autoclose_warn": "자동 완료하지 못했어요"}[kind]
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


def cleanup(cfg, delete=False):
    """운영진 로그 채널에서 봇이 쓴 '에필로그 봇 오류' 알림만 찾아 정리 (기본은 개수만 세는 드라이런).
    실제 삭제는 --delete 와 DRY_RUN=false 가 둘 다 있어야 함. 14일 안 글은 일괄, 그 이전은 하나씩 삭제."""
    ch = cfg.get("log_channel_id") or cfg.get("report_channel_id")
    me = api("GET", "/users/@me")["id"]
    mark = "⚠️ **에필로그 봇 오류**"
    hits, before = [], None
    for _ in range(100):  # 최대 1만 개 확인
        q = f"/channels/{ch}/messages?limit=100" + (f"&before={before}" if before else "")
        msgs = api("GET", q) or []
        if not msgs:
            break
        hits += [m["id"] for m in msgs if m["author"]["id"] == me and (m.get("content") or "").startswith(mark)]
        before = msgs[-1]["id"]
        if len(msgs) < 100:
            break
    cutoff = (time.time() - 13.5 * 86400) * 1000  # 일괄 삭제 한도(14일)보다 여유 있게
    fresh = [i for i in hits if snow_ms(i) >= cutoff]
    old = [i for i in hits if snow_ms(i) < cutoff]
    print(f"오류 알림 {len(hits)}개 (14일 이내 {len(fresh)}개 일괄, 그 이전 {len(old)}개 개별)", flush=True)
    if not delete or DRY:
        print("드라이런: 아무것도 지우지 않았습니다. 지우려면 --delete 와 DRY_RUN=false 가 필요합니다.", flush=True)
        return
    for i in range(0, len(fresh), 100):
        part = fresh[i:i + 100]
        if len(part) == 1:
            api("DELETE", f"/channels/{ch}/messages/{part[0]}")
        else:
            api("POST", f"/channels/{ch}/messages/bulk-delete", {"messages": part})
    for i in old:
        api("DELETE", f"/channels/{ch}/messages/{i}")
    print(f"삭제 완료: {len(hits)}개", flush=True)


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
    tasks = ("verify", "audit", "distribute", "autoclose", "archive", "distcheck", "backfill", "unpaid", "poll", "poll_remind", "suggest", "remind", "check", "selftest", "cleanup", "auto")
    if len(sys.argv) < 2 or sys.argv[1] not in tasks:
        sys.exit("사용법: python epilogue_bot.py verify|audit|distribute|unpaid|poll|poll_remind|suggest|remind|check|auto [config.json]")
    with open(sys.argv[2] if len(sys.argv) > 2 else "config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    run_task(cfg, sys.argv[1])


AUTO_PARTS = ["verify", "audit", "distribute", "autoclose", "archive", "rest"]


def run_task(cfg, task, parts=None):
    """작업 하나 실행 (GitHub Actions 1회 실행과 상시 봇의 주기 실행이 함께 씀).
    parts: auto의 일부 단계만 (AUTO_PARTS 중). 상시 봇이 단계 사이에 버튼 작업을 끼워 넣으려고 나눠 부름."""
    from datetime import datetime, timezone
    errors = []

    def want(name):
        return task == name or (task == "auto" and (parts is None or name in parts))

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
            try:  # 같은 오류는 24시간에 한 번만 알림 (매 실행마다 반복 방지)
                sig = f"{name}:{str(e)[:200]}"
                st = load_state()
                seen = st.setdefault("err_seen", {})
                if time.time() - seen.get(sig, 0) >= 24 * 3600:
                    notify(cfg, f"⚠️ **에필로그 봇 오류** ({name}): {str(e)[:500]}")
                    if not DRY:
                        seen[sig] = time.time()
                        save_state(st)
            except Exception:
                pass
            return False

    if task == "check":
        check(cfg)
        return
    if task == "selftest":
        selftest(cfg)
        return
    if task == "cleanup":
        cleanup(cfg, delete="--delete" in sys.argv)
        return
    if task == "distcheck":
        distcheck(cfg)
        return
    if task == "backfill":
        backfill(cfg)
        return
    if want("verify"):
        run("verify", verify)
    if want("audit"):
        run("audit", audit)
    if want("distribute"):
        run("distribute", distribute)
    if want("autoclose"):  # 직접 실행하면 6시간 대기 없이 바로 확인
        run("autoclose", lambda c: autoclose(c, force=task == "autoclose"))
    if want("archive"):
        run("archive", archive_done)
    if task == "auto" and parts is not None and "rest" not in parts:
        if errors:
            raise errors[0]
        return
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
    # 수요일 20:00 KST(= 11:00 UTC) 이후 ~ 목요일 17:00 KST 전: 투표 마감 안내 1회 (투표당 한 번)
    st = load_state()
    rem_due = (task == "auto" and cfg.get("poll_remind", {}).get("enabled", True)
               and ((now.weekday() == 2 and now.hour >= 11) or (now.weekday() == 3 and now.hour < 8))
               and st.get("poll_message") and st.get("poll_remind_for") != st["poll_message"]["id"])
    if rem_due and posted_recently(cfg, "poll_remind", hours=30):
        rem_due = False
        if not DRY:
            st["poll_remind_for"] = st["poll_message"]["id"]
            save_state(st)
    if task == "poll_remind" or rem_due:
        run("poll_remind", poll_remind)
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
