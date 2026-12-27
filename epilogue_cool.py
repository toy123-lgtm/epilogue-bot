"""레이드 입장 기록·일정표·알림 (상시 봇 전용)

메이플랜드 레이드는 입장한 시각부터 다시 들어갈 수 있을 때까지의 대기 시간이 정해져 있음
(자쿰은 24시간, 나머지는 7일). 같이 가는 사람과 시각이 매번 달라서 '파티(입장 1회)' 단위로 기록함.

- 버튼판의 레이드 버튼 → 같이 들어간 사람 고르기 → 채널에 파티 카드 1개 (멘션 알림 없음)
  · 혼테일처럼 길드 전체가 가는 레이드(all)는 사람 고르기 없이 바로 기록
- 다시 입장 가능해지는 시각에 그 카드에 답글로 1번 알림. 🔔 알림 받기를 누른 사람만 멘션 (기본은 아무도 안 받음)
- 일정표: 채널의 고정 메시지 1개는 안내+버튼만. [이번 주 내 일정]·[이번 달 달력]·/달력·/쿨타임은 누른 사람이 낀 파티만 그 사람에게만 보여줌
- 개인 DM은 보내지 않음

기록: state["raid"] = {"seq": n, "parties": {pid: {...}}, "board": {"ch", "msg", "day"}}
  파티 = {"raid", "at"(입장 ms), "members"(유저ID 목록, 길드 전체면 "all"), "by", "subs", "ch", "msg", "sent",
          "out"(본인 기록을 뺀 사람, 카드에 '빠짐'으로 표시)}
- 카드의 '내 기록 빼기'는 누른 사람 기록만 빼고 다른 파티원 기록은 그대로 둠
- 카드의 '분배글 만들기': 판매 후 필요할 때 파티원이 누르면 봇이 그 레이드 분배금 포럼에 글을 대신 올림
  (파티원 멘션은 알림 없음, 미지급 태그, 체크리스트 글쓴이 = 누른 사람). 파티당 1개. p["post"] = 글(스레드) ID
"""
import re
import time
from datetime import datetime, timedelta, timezone

import epilogue_bot as bot

KST = timezone(timedelta(hours=9))
H = 3600 * 1000
DAY = 24 * H
DEFAULT_RAIDS = [
    {"key": "zakum", "name": "자쿰", "emoji": "🔥", "hours": 24, "color": "#a1412f"},
    {"key": "cwk", "name": "크림슨우드", "emoji": "🏰", "hours": 168, "color": "#6b4fa0"},
    {"key": "toad", "name": "두꺼비", "emoji": "🐸", "hours": 168, "color": "#3a7d44"},
    {"key": "malay", "name": "말레이시아", "emoji": "🌴", "hours": 168, "color": "#2f6fa1"},
    {"key": "neotokyo", "name": "네오도쿄", "emoji": "🗼", "hours": 168, "color": "#b0457a"},
    {"key": "horntail", "name": "혼테일", "emoji": "🐉", "hours": 168, "all": True, "color": "#8a6d1e", "hidden": True},
]
WD = "월화수목금토일"


def conf(cfg):
    c = cfg.get("cooldown", {})
    return c, {r["key"]: r for r in (c.get("raids") or DEFAULT_RAIDS)}


def active(cfg):
    """버튼판·일정표·달력·/쿨타임에 보이는 레이드. hidden(예: 혼테일)은 예전 기록이 깨지지 않게 설정엔 남겨 두고 숨김."""
    return {k: r for k, r in conf(cfg)[1].items() if not r.get("hidden")}


def raid(cfg, key):
    return conf(cfg)[1].get(key) or {"key": key, "name": key, "emoji": "", "hours": 168}


def label(cfg, key):
    r = raid(cfg, key)
    return f"{r['emoji']} {r['name']}".strip()


def next_at(cfg, p):
    return p["at"] + int(float(raid(cfg, p["raid"]).get("hours", 168)) * H)


def kst(ms):
    return datetime.fromtimestamp(ms / 1000, KST)


def when(ms):
    t = kst(ms)
    return f"{t.month}/{t.day}({WD[t.weekday()]}) {t.hour:02d}:{t.minute:02d}"


def hm(ms):
    t = kst(ms)
    return f"{t.hour:02d}:{t.minute:02d}"


def now_ms():
    return int(time.time() * 1000)


def parse_at(text, now=None):
    """입장 시각 입력 해석 (한국 시간). 비우면 지금.
    예) 21:30 (아직 안 지났으면 어제) / 어제 21:30 / 12/8 21:30 / 오후 9시 / 30분전 / 2시간전
    알아볼 수 없거나 미래·8일 넘게 지난 시각이면 None."""
    now = now or now_ms()
    n = kst(now)
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s or s in ("지금", "방금"):
        return now
    m = re.fullmatch(r"(\d+) ?(분|시간) ?전", s)
    if m:
        t = now - int(m[1]) * (60000 if m[2] == "분" else H)
    else:
        m = re.fullmatch(r"(?:(어제|그제|(\d{1,2})[/.](\d{1,2}))\.? ?)?(?:(오전|오후) ?)?(\d{1,2})(?::|시) ?(\d{2})?(?: ?분)?", s)
        if not m:
            return None
        hh, mm = int(m[5]), int(m[6] or 0)
        if m[4] == "오후" and hh < 12:
            hh += 12
        if m[4] == "오전" and hh == 12:
            hh = 0
        if hh > 23 or mm > 59:
            return None
        if m[2]:
            try:
                d = n.replace(month=int(m[2]), day=int(m[3]), hour=hh, minute=mm, second=0, microsecond=0)
            except ValueError:
                return None
            if d > n + timedelta(minutes=5):
                d = d.replace(year=d.year - 1)
        else:
            back = {"어제": 1, "그제": 2}.get(m[1] or "", 0)
            d = n.replace(hour=hh, minute=mm, second=0, microsecond=0) - timedelta(days=back)
            if not back and d > n + timedelta(minutes=5):
                d -= timedelta(days=1)
        t = int(d.timestamp() * 1000)
    if t > now + 5 * 60000 or now - t > 8 * DAY:
        return None
    return t


def _st():
    st = bot.load_state()
    r = st.setdefault("raid", {})
    r.setdefault("parties", {})
    r.setdefault("seq", 0)
    return st, r


def in_party(p, uid):
    if p["members"] == "all":
        return uid not in p.get("out", [])
    return uid in p["members"]


def _who(p, cfg, short=True):
    out = p.get("out", [])
    if p["members"] == "all":
        if not out:
            return "길드 전체"
        if short:
            return f"길드 전체 (빠짐 {len(out)}명)"
        return "길드 전체 (빠짐: " + " ".join(f"<@{u}>" for u in out) + ")"
    ms = p["members"]
    if short:
        return f"<@{ms[0]}>" + (f" 외 {len(ms) - 1}명" if len(ms) > 1 else "")
    return " ".join(f"<@{u}>" for u in ms) + (" (빠짐: " + " ".join(f"<@{u}>" for u in out) + ")" if out else "")


def can_edit(cfg, p, uid, roles):
    return (uid == p["by"] or (p["members"] != "all" and uid in p["members"])
            or bool(set(cfg["staff_role_ids"]) & set(roles or [])))


# ---------- 사용 통계 (개인정보 최소화: 유저ID는 해시 앞 10자만, 8주 지나면 삭제) ----------

def week_key(ms):
    y, w, _ = kst(ms).isocalendar()
    return f"{y}-W{w:02d}"


def _h(uid):
    import hashlib
    return hashlib.sha256(f"epilogue:{uid}".encode()).hexdigest()[:10]


USAGE_LABEL = {"record": "📝 입장 기록", "add": "➕ 인원 추가", "subs": "🔔 알림 신청", "views": "📅 일정 조회"}


def track(st, kind, users=(), raid_key=None, now=None, actor=None):
    """주별 집계: records(레이드별), subs, alerts, views + 활성 사용자(해시) 수.
    actor가 있으면 운영진용 사용 기록(누가·언제·무엇)도 남김 (최근 8주, 최대 3000건)."""
    now = now or now_ms()
    if actor is not None:
        lg = st.setdefault("raid", {}).setdefault("usage", [])
        lg.append({"t": now, "u": str(actor), "k": kind, "r": raid_key})
        cut = now - 56 * DAY
        while lg and (lg[0]["t"] < cut or len(lg) > 3000):
            lg.pop(0)
    stats = st.setdefault("raid", {}).setdefault("stats", {})
    wk = stats.setdefault(week_key(now), {"records": {}, "subs": 0, "alerts": 0, "views": 0, "users": []})
    if kind == "record":
        wk["records"][raid_key] = wk["records"].get(raid_key, 0) + 1
    elif kind in ("subs", "alerts", "views"):
        wk[kind] += 1
    for u in users:
        hu = _h(u)
        if hu not in wk["users"]:
            wk["users"].append(hu)
    for k in sorted(stats)[:-8]:  # 최근 8주만 보관
        stats.pop(k)


def stats_text(cfg, now=None):
    now = now or now_ms()
    _, r = _st()
    stats = r.get("stats", {})
    this = week_key(now)
    last = week_key(now - 7 * DAY)

    def line(wk):
        w = stats.get(wk) or {"records": {}, "subs": 0, "alerts": 0, "views": 0, "users": []}
        recs = " · ".join(f"{label(cfg, k)} {w['records'].get(k, 0)}" for k in active(cfg))
        return (f"입장 기록 {sum(w['records'].values())}건 ({recs})\n"
                f"　🔔 신청 {w['subs']}회 · 알림 발송 {w['alerts']}회 · 일정 조회(/쿨타임·/달력) {w['views']}회 · "
                f"참여 인원 {len(w['users'])}명")
    total = {}
    for w in stats.values():
        for k, v in w["records"].items():
            total[k] = total.get(k, 0) + v
    active_subs = sum(len(p.get("subs", [])) for p in r["parties"].values() if not p.get("sent"))
    return ("📊 **레이드 입장 기록 사용 현황** (나에게만 보임)\n"
            f"**이번 주** {line(this)}\n**지난주** {line(last)}\n"
            f"최근 {len(stats)}주 누적 기록 {sum(total.values())}건 · 지금 알림 대기 중인 🔔 {active_subs}개\n"
            "-# 참여 인원 = 기록하거나 기록에 포함되거나 🔔·조회한 사람 수 (누가 썼는지는 운영진이 /사용기록으로 확인할 수 있어요)")


def usage_text(cfg, now=None, days=14):
    """운영진 전용: 최근 N일 기능별 사용자 목록 (기록 로그 + 아직 남아 있는 파티 기록자)."""
    now = now or now_ms()
    _, r = _st()
    per = {}
    for e in r.get("usage", []):
        if e["t"] >= now - days * DAY:
            d = per.setdefault(e["u"], {})
            d[e["k"]] = d.get(e["k"], 0) + 1
            d["last"] = max(d.get("last", 0), e["t"])
    older = {}
    for p in r["parties"].values():
        if p["by"] not in per:
            older[p["by"]] = older.get(p["by"], 0) + 1
    lines = [f"🔎 **최근 {days}일 사용 기록** (운영진만 보임)"]
    for u, d in sorted(per.items(), key=lambda x: -x[1]["last"]):
        acts = " ".join(f"{USAGE_LABEL[k]} {d[k]}" for k in USAGE_LABEL if k in d)
        lines.append(f"<@{u}> {acts} · 마지막 {when(d['last'])}")
    if len(lines) == 1:
        lines.append("기록 없음 (이 기능은 업데이트 이후부터 기록돼요)")
    if older:
        lines.append("-# 사용 기록 도입 전 입장 기록자(현재 남은 파티): "
                     + " ".join(f"<@{u}>×{n}" for u, n in older.items()))
    lines.append("-# 알림 신청자는 현재 대기 중인 파티 카드에서도 볼 수 있어요. 기록은 8주 후 자동 삭제.")
    return "\n".join(lines)[:1900]


# ---------- 화면 ----------

def board_buttons(cfg):
    btns = [{"type": 2, "style": 1, "custom_id": f"raid:pick:{k}", "label": r["name"],
             "emoji": {"name": r["emoji"]}} for k, r in active(cfg).items()]
    return [{"type": 1, "components": btns[i:i + 5]} for i in range(0, len(btns), 5)]


def panel(cfg):
    lines = []
    for r in active(cfg).values():
        cd = "24시간" if float(r.get("hours", 168)) == 24 else f"{float(r.get('hours', 168)) / 24:g}일"
        lines.append(f"{r['emoji']} {r['name']} {cd}" + (" (길드 전체)" if r.get("all") else ""))
    return {"content": "🗓️ **레이드 입장 기록**\n"
                       "파티가 **입장하면 한 명만** 그 레이드 버튼을 누르고 같이 간 사람을 골라 주세요.\n"
                       "다시 들어갈 수 있는 시각에 이 채널에 **한 번만** 알려요. "
                       "멘션은 파티 카드에서 **🔔 알림 받기**를 누른 사람만 받아요.\n"
                       "-# 재입장 대기: " + " · ".join(lines) + " · 월간: `/달력`",
            "components": board_buttons(cfg), "allowed_mentions": {"parse": []}}


def card(cfg, pid, p):
    subs = len(p.get("subs", []))
    body = (f"{label(cfg, p['raid'])} 입장 기록 · **{when(p['at'])}**\n"
            f"다시 입장 가능: **{when(next_at(cfg, p))}부터**\n"
            f"파티: {_who(p, cfg, short=False)}\n"
            + (f"📝 분배글: <#{p['post']}>\n" if p.get("post") else "")
            + f"-# 🔔 알림 받는 사람 {subs}명 · 기록: <@{p['by']}>")
    btns = [{"type": 2, "style": 3, "custom_id": f"raid:sub:{pid}", "label": "알림 받기", "emoji": {"name": "🔔"}},
            {"type": 2, "style": 2, "custom_id": f"raid:unsub:{pid}", "label": "그만 받기", "emoji": {"name": "🔕"}},
            {"type": 2, "style": 2, "custom_id": f"raid:time:{pid}", "label": "시각 수정", "emoji": {"name": "🕘"}},
            {"type": 2, "style": 4, "custom_id": f"raid:del:{pid}", "label": "내 기록 빼기"}]
    rows = [{"type": 1, "components": btns}]
    if p["members"] != "all":
        btns.insert(2, {"type": 2, "style": 1, "custom_id": f"raid:post:{pid}", "label": "분배글 고치기" if p.get("post") else "분배글 만들기",
                        "emoji": {"name": "📝"}})
        rows.append({"type": 1, "components": [  # 한 줄에 버튼 5개까지라 둘째 줄 (아이템 추첨은 별도 채널에서 해서 뺌)
            {"type": 2, "style": 2, "custom_id": f"raid:add:{pid}", "label": "인원 추가", "emoji": {"name": "➕"}}]})
        if p.get("parent") and not p.get("room"):  # 파티 스레드: 인원 추가·빼기는 [인원 관리] 하나로, 📣는 채팅이 쌓이면 맨 아래 줄로 따라와서 카드엔 없음
            rows[1]["components"] = [{"type": 2, "style": 2, "custom_id": f"raid:mem:{pid}", "label": "인원 관리",
                                      "emoji": {"name": "👥"}}, RENAME, CLOSE, REJOIN]
    return {"content": body[:1990], "components": rows, "allowed_mentions": {"parse": []}}


def weekly(cfg, parties, now=None, uid=None):
    """오늘부터 7일 동안 다시 입장 가능해지는 파티 목록 (날짜별). uid를 주면 그 사람이 낀 파티만 (나에게만 보이는 화면용)."""
    now = now or now_ms()
    if uid:
        parties = {k: p for k, p in parties.items() if in_party(p, uid)}
    today = kst(now).replace(hour=0, minute=0, second=0, microsecond=0)
    start = int(today.timestamp() * 1000)
    days = [[] for _ in range(7)]
    shown = active(cfg)
    for p in parties.values():
        if p["raid"] not in shown:
            continue
        t = next_at(cfg, p)
        i = (t - start) // DAY
        if 0 <= i < 7:
            days[i].append((t, p))
    end = today + timedelta(days=6)
    title = "내 레이드 이번 주 입장 가능 일정" if uid else "이번 주 레이드 입장 가능 일정"
    lines = [f"📅 **{title}** ({today.month}/{today.day} ~ {end.month}/{end.day})"]
    empty = []
    for i, items in enumerate(days):
        d = today + timedelta(days=i)
        name = f"{WD[d.weekday()]} {d.month}/{d.day}" + (" · 오늘" if i == 0 else "")
        if not items:
            empty.append(name)
            continue
        if empty:
            lines.append(f"-# {', '.join(empty)}: 없음")
            empty = []
        lines.append(f"**{name}**")
        for t, p in sorted(items, key=lambda x: x[0]):
            mark = " ✅" if t <= now else ""
            lines.append(f"　{label(cfg, p['raid'])} {hm(t)}~ · {_who(p, cfg)}{mark}")
    if empty:
        lines.append(f"-# {', '.join(empty)}: 없음")
    if not any(days):
        lines.append("이번 주에 다시 입장 가능해지는 내 파티가 없어요. 입장할 때 버튼판에서 기록하면 "
                     "여기와 달력에 '🔥 자쿰 21:30~ · @이름'처럼 떠요.")
    lines.append("-# 시간은 '그때부터 입장 가능' · ✅ 지금 가능 · 내가 같이 간 파티만 보여요 (나에게만 보임)")
    return {"content": "\n".join(lines)[:1990], "allowed_mentions": {"parse": []}}


def my_week(cfg, uid, now=None):
    """주간 일정표의 [📅 이번 주 내 일정] 버튼. 누른 사람이 낀 파티만, 누른 사람에게만."""
    view(uid)
    _, r = _st()
    return weekly(cfg, r["parties"], now, uid)["content"]


def board(cfg):
    """채널에 고정된 일정표 메시지. 다른 사람 일정은 안 보이게 안내와 버튼만 두고, 내용은 누른 사람에게만 보여줌."""
    return {"content": "📅 **레이드 일정 보기** (누른 사람에게만 보여요)\n"
                       "• **이번 주 내 일정**: 내가 같이 간 파티가 언제부터 다시 입장 가능한지\n"
                       "• **이번 달 달력**: 내 파티 일정을 달력으로\n"
                       "-# 이번 달 달력은 `/달력`",
            "components": BOARD_BUTTONS, "allowed_mentions": {"parse": []}}


# 주간 일정표 아래 버튼. custom_id로 처리해서 봇을 다시 켜도 그대로 동작함.
# 버튼을 바꾸면 BOARD_VER를 올려야 기존 일정표 메시지에 반영됨 (내용이 같으면 수정을 생략하므로)
BOARD_VER = "4"
BOARD_BUTTONS = [{"type": 1, "components": [
    {"type": 2, "style": 1, "custom_id": "raid:week:", "label": "이번 주 내 일정", "emoji": {"name": "📅"}},
    {"type": 2, "style": 2, "custom_id": "raid:cal:", "label": "이번 달 달력", "emoji": {"name": "📆"}}]}]


def view(uid):
    st, _ = _st()
    track(st, "views", [uid], actor=uid)
    bot.save_state(st)


def listing(cfg, uid, now=None):
    now = now or now_ms()
    view(uid)
    _, r = _st()
    latest = {}  # 레이드마다 내가 낀 가장 최근 입장
    shown = active(cfg)
    for p in r["parties"].values():
        if not in_party(p, uid) or p["raid"] not in shown:
            continue
        if p["raid"] not in latest or p["at"] > latest[p["raid"]]["at"]:
            latest[p["raid"]] = p
    if not latest:
        return "기록된 입장이 없어요. 파티가 입장하면 버튼판에서 레이드 버튼으로 기록해 주세요."
    lines = ["🗓️ **내 레이드 다음 입장 가능 시각**"]
    for key in active(cfg):
        if key in latest:
            p = latest[key]
            t = next_at(cfg, p)
            state = "🟢 지금 가능" if t <= now else f"⏳ {left(t - now)} 남음"
            lines.append(f"{label(cfg, key)}: {when(t)}부터 · {state} (지난 입장 {when(p['at'])})")
    return "\n".join(lines)


def left(ms):
    m = int(ms // 60000)
    d, m = divmod(m, 1440)
    h, m = divmod(m, 60)
    return (f"{d}일 " if d else "") + (f"{h}시간 " if h else "") + (f"{m}분" if not d else "")


# ---------- 기록 ----------

def record(cfg, key, by, members, ch, at_text=None, now=None, src=None, room_parent=None, reuse=None):
    """파티 입장 기록 + 채널에 카드 게시. (성공 여부, 누른 사람에게만 보일 안내)
    room_parent: ch가 비공개 대화방(스레드)이면 그 부모 채널 — 새 파티 스레드를 만들지 않고 카드를 그 방에 올림(방 하나로 합침).
    reuse: ch 아래의 이 파티 스레드를 이어 씀(새 스레드를 만들지 않음)."""
    if key not in active(cfg):
        return False, "모르는 레이드예요."
    now = now or now_ms()
    at = parse_at(at_text, now)
    if at is None:
        return False, "시각을 못 알아봤어요. 예: `21:30`, `어제 21:30`, `12/8 21:30`, `30분전`"
    if raid(cfg, key).get("all"):
        members = "all"
    else:
        members = list(dict.fromkeys([str(by)] + [str(u) for u in members]))[:25]
    st, r = _st()
    ch = str(ch)
    for q in r["parties"].values():  # 파티 스레드 안(알림의 버튼 등)에서 기록하면 원래 채널에 새 스레드
        if q.get("ch") == ch and q.get("parent"):
            if q.get("room"):  # 대화방 안의 알림·카드 버튼으로 다시 기록: 그 방에 그대로
                room_parent = room_parent or q["parent"]
            else:
                reuse = reuse or q["ch"]  # 파티 스레드 안에서 다시 기록하면 새 스레드 대신 그 스레드를 이어 씀 (토이 12/27)
                ch = q["parent"]
            break
    if room_parent and members == "all":  # 길드 전체 레이드는 모두 보이는 기록 채널에
        ch = str(cfg.get("group", {}).get("record_channel_id") or ch)
        room_parent = None
    dup = clash(cfg, r["parties"], key, members, at)
    if dup:
        return False, dup
    r["seq"] += 1
    pid = f"p{r['seq']}"
    p = {"raid": key, "at": at, "members": members, "by": str(by), "subs": [], "ch": str(ch), "sent": False}
    if src:
        p["src"] = str(src)  # 소그룹-대화 글: 분배가 끝나면 같이 보관
    if room_parent and members != "all":
        p["parent"], p["room"] = str(room_parent), True  # 카드가 비공개 대화방 안에 있음 (방은 기록과 별개로 남김)
    old_cards = []
    if reuse and members != "all":
        for old in [k for k, q in r["parties"].items() if q.get("ch") == str(reuse)]:
            if r["parties"][old].get("msg"):
                old_cards.append(r["parties"][old]["msg"])
            r["parties"].pop(old)  # 겹치는 쿨타임은 위에서 걸렀으므로 끝난 기록
        p["ch"], p["parent"] = str(reuse), ch
    r["parties"][pid] = p
    track(st, "record", [by] + ([] if members == "all" else members), key, now, actor=by)
    if not bot.DRY:
        if not (p.get("room") or reuse) and members != "all" and conf(cfg)[0].get("private_threads", True):
            tid = party_thread(cfg, key, at, members, ch)
            if tid:
                p["ch"], p["parent"] = tid, ch
        msg = bot.thread_call(p["ch"], "POST", f"/channels/{p['ch']}/messages", card(cfg, pid, p))
        p["msg"] = msg["id"]
        if p.get("parent"):  # 카드를 먼저 올리고 사람을 넣어야 카드 알림이 안 감
            if not p.get("room"):
                pin_card(p["ch"], p["msg"])
            for om in old_cards:  # 이어 쓰는 스레드의 예전 카드(고정 포함)는 지움
                try:
                    bot.thread_call(p["ch"], "DELETE", f"/channels/{p['ch']}/messages/{om}")
                except RuntimeError as e:
                    bot.log(f"예전 카드 삭제 실패 ({str(e)[:80]})")
            if reuse:
                _retitle(cfg, p)
            quiet_add(p["ch"], members)
    bot.save_state(st)
    refresh_board(cfg, now=now)
    bot.log(f"레이드 기록: {key}")
    where = ("\n카드는 이 대화방에 올렸어요." if p.get("room")
             else f"\n카드는 파티원만 보이는 <#{p['ch']}> 스레드에 올렸어요." if p.get("parent") else "")
    return True, (f"{label(cfg, key)} 기록했어요. 다시 입장 가능: **{when(next_at(cfg, p))}부터**{where}\n"
                  "-# 알림이 필요하면 카드에서 🔔 알림 받기를 눌러 주세요.")


def thread_gone(cfg, tid):
    """누가 파티 스레드를 직접 지웠을 때: 그 스레드의 입장 기록도 지움 (쿨타임·일정에서 빠짐). 지운 기록 수."""
    st, r = _st()
    gone = [pid for pid, p in r["parties"].items() if p.get("parent") and p.get("ch") == str(tid)]
    for pid in gone:
        r["parties"].pop(pid)
        bot.log(f"파티 스레드가 삭제돼 입장 기록도 지움: {pid}")
    if gone:
        bot.save_state(st)
        refresh_board(cfg)
    return len(gone)


def prune_gone(cfg):
    """봇이 꺼져 있을 때 지워진 파티 스레드 정리 (반영 때 1번). 스레드가 없으면(404) 기록도 지움."""
    _, r = _st()
    n = 0
    for p in list(r["parties"].values()):
        if not p.get("parent"):
            continue
        try:
            if bot.api("GET", f"/channels/{p['ch']}") is None:  # 404 = 지워진 스레드
                n += thread_gone(cfg, p["ch"])
        except RuntimeError:
            pass
    return n


def migrate_private(cfg):
    """비공개 스레드 기능 전에 채널에 공개로 올라간 카드를 파티원 전용 스레드로 옮김 (기록·🔔 신청 그대로).
    새 스레드에 카드를 다시 올리고 채널의 예전 카드는 지움. 스레드를 못 만들면 그대로 둠. 옮긴 개수 반환."""
    if bot.DRY or not conf(cfg)[0].get("private_threads", True):
        return 0
    st, r = _st()
    moved = 0
    for pid, p in r["parties"].items():
        if p.get("parent") or p["members"] == "all" or not p.get("msg"):
            continue
        tid = party_thread(cfg, p["raid"], p["at"], p["members"], p["ch"])
        if not tid:
            break  # 권한 없음 등: 나머지도 안 될 것
        old_ch, old_msg = p["ch"], p["msg"]
        msg = bot.api("POST", f"/channels/{tid}/messages", card(cfg, pid, dict(p, ch=tid, parent=old_ch)))
        p["ch"], p["parent"], p["msg"] = tid, old_ch, msg["id"]
        pin_card(tid, msg["id"], lambda t, m, path: bot.api(m, path))
        quiet_add(tid, p["members"])
        bot.save_state(st)
        try:
            bot.api("DELETE", f"/channels/{old_ch}/messages/{old_msg}")
        except RuntimeError as e:
            bot.log(f"예전 공개 카드 삭제 실패 ({str(e)[:80]})")
        moved += 1
        bot.log(f"공개 카드 → 파티 스레드: {pid}")
    return moved


def party_thread(cfg, key, at, members, ch):
    """파티원만 보이는 비공개 스레드를 만듦. 실패하면(권한 없음 등) None → 채널에 공개 카드.
    사람은 여기서 넣지 않음: 카드를 먼저 올린 뒤 quiet_add로 넣어야 알림이 안 감.
    7일 동안 조용하면 자동 보관(목록에서 숨음). 알림·카드 수정 때는 보관을 풀고 씀."""
    try:
        th = bot.api("POST", f"/channels/{ch}/threads", {
            "name": f"{label(cfg, key)} {when(at)} 파티"[:100], "type": 12,
            "invitable": False, "auto_archive_duration": 10080})  # 주 1회 대화도 안 접히게 7일(최대)
    except RuntimeError as e:
        bot.log(f"파티 스레드 만들기 실패 → 공개 카드 ({str(e)[:100]})")
        return None
    return th["id"]


# ---------- 알림 없이 스레드에 사람 넣기 ----------
# thread-members PUT은 사람마다 'OO님이 OO님을 추가했어요' 시스템 메시지를 남겨, 넣는 사람 수만큼 알림이 감
# (먼저 들어온 사람은 뒤에 들어온 사람 수만큼 또 받음). 대신 봇 메시지를 멘션으로 '수정'하면
# 디스코드가 멘션된 사람을 스레드에 넣는데, 수정은 알림을 보내지 않고 시스템 메시지도 없음.
# 수정으로 안 들어간 사람만 예전 방식(PUT)으로 넣음.

SILENT = 4096  # 메시지 flags: SUPPRESS_NOTIFICATIONS (@silent, 푸시·배지 알림 없음)
ADD_CHUNK = 40  # 메시지 하나에 넣을 멘션 수 (2000자 안쪽)


ADD_WAIT = 1.5  # 수정으로 넣은 뒤 멤버 목록을 확인하기 전 대기(초)


def quiet_add(tid, ids):
    """ids를 스레드 tid에 알림 없이 넣음. 반환: (넣은 ID, 못 넣은 ID)."""
    ids = [str(u) for u in dict.fromkeys(str(i) for i in ids) if u]
    if not ids or bot.DRY:
        return ids, []
    edited = False
    try:
        msg = bot.thread_call(tid, "POST", f"/channels/{tid}/messages", {
            "content": "-# 멤버를 넣는 중…", "flags": SILENT, "allowed_mentions": {"parse": []}})
        mid = msg["id"]
        for i in range(0, len(ids), ADD_CHUNK):
            chunk = ids[i:i + ADD_CHUNK]
            bot.thread_call(tid, "PATCH", f"/channels/{tid}/messages/{mid}", {
                "content": " ".join(f"<@{u}>" for u in chunk), "allowed_mentions": {"parse": [], "users": chunk}})
            edited = True
        try:
            bot.thread_call(tid, "DELETE", f"/channels/{tid}/messages/{mid}")
        except RuntimeError as e:
            bot.log(f"멤버 넣기용 메시지 삭제 실패 ({str(e)[:80]})")
    except (RuntimeError, KeyError, TypeError) as e:
        bot.log(f"조용히 넣기 실패 → 하나씩 추가 ({str(e)[:80]})")
    inside = None
    if edited:
        time.sleep(ADD_WAIT)  # 수정 반영 대기
        try:
            rows = bot.api("GET", f"/channels/{tid}/thread-members")
            if isinstance(rows, list):
                inside = {str(m.get("user_id") or m.get("id")) for m in rows}
        except RuntimeError as e:
            bot.log(f"스레드 멤버 확인 실패 → 수정으로 들어갔다고 봄 ({str(e)[:80]})")
        if inside is None:
            return ids, []
    ok, bad = [], []
    for u in ids:
        if inside is not None and u in inside:
            ok.append(u)
            continue
        try:  # 남은 사람만 예전 방식 (이 사람마다 시스템 메시지 1개)
            bot.thread_call(tid, "PUT", f"/channels/{tid}/thread-members/{u}")
            ok.append(u)
        except RuntimeError as e:
            bot.log(f"스레드 멤버 추가 실패 ({str(e)[:80]})")
            bad.append(u)
    if inside is not None and len(ok) > len([u for u in ids if u in inside]):
        bot.log(f"수정으로 안 들어가 직접 추가: {len(ok) - len([u for u in ids if u in inside])}명")
    return ok, bad


def drop_pin_notice(tid, mid):
    """고정하면 생기는 '메시지를 고정했어요' 시스템 메시지(type 6)를 지움. 실패해도 그만."""
    try:
        for m in bot.api("GET", f"/channels/{tid}/messages?limit=5") or []:
            if isinstance(m, dict) and m.get("type") == 6 and str((m.get("message_reference") or {}).get("message_id")) == str(mid):
                bot.thread_call(tid, "DELETE", f"/channels/{tid}/messages/{m['id']}")
    except RuntimeError as e:
        bot.log(f"고정 안내 메시지 삭제 실패 ({str(e)[:80]})")


def pin_card(tid, mid, call=None):
    """파티 카드를 스레드 맨 위에 고정 (대화가 쌓여도 버튼이 보이게). 고정 안내 시스템 메시지는 지움.
    실패(봇에 메시지 고정/관리 권한 없음, 고정 50개 초과 등)해도 카드 게시에는 영향 없음."""
    call = call or bot.thread_call
    try:
        call(tid, "PUT", f"/channels/{tid}/pins/{mid}")
    except RuntimeError as e:
        bot.log(f"파티 카드 고정 실패 — 봇에 메시지 고정/관리 권한 필요 ({str(e)[:100]})")
        return False
    drop_pin_notice(tid, mid)
    return True


def clash(cfg, parties, key, members, at):
    """같은 레이드에 이미 쿨타임 중인 사람이 있으면 안내 문구 (중복 기록 막기). 없으면 None."""
    for pid, p in parties.items():
        if p["raid"] != key or abs(at - p["at"]) >= next_at(cfg, p) - p["at"]:  # 쿨타임이 안 겹치면 별개 입장
            continue
        if p["members"] == "all" or members == "all":
            who = "길드 전체"
        else:
            both = [u for u in members if u in p["members"]]
            if not both:
                continue
            who = " ".join(f"<@{u}>" for u in both)
        link = (f" · [카드 보기](https://discord.com/channels/{cfg.get('guild_id')}/{p['ch']}/{p['msg']})"
                if p.get("msg") and cfg.get("guild_id") else "")
        return (f"이미 기록돼 있어요: {who} — {label(cfg, key)} {when(p['at'])} 입장{link}\n"
                f"-# 다시 입장 가능: {when(next_at(cfg, p))}부터. 시각이 틀렸으면 그 카드의 🕘 시각 수정, "
                "다른 파티로 갔으면 그 카드에서 내 기록 빼기 후 다시 기록해 주세요.")
    return None


def _edit_card(cfg, pid, p):
    if p.get("msg") and not bot.DRY:
        try:
            bot.thread_call(p["ch"], "PATCH", f"/channels/{p['ch']}/messages/{p['msg']}", card(cfg, pid, p))
        except RuntimeError as e:
            bot.log(f"카드 수정 실패 ({str(e)[:80]})")


CARD_V = 6  # 카드 버튼 줄이 바뀔 때 올림 (📣·📁 = 2, ✏️ = 3, 🎲 빼고 ➖ 인원 빼기 = 4, 🔁 다시 입장 + 카드 고정 = 5, 👥 인원 관리로 합치고 📣 뺌 = 6)


def refresh_cards(cfg):
    """반영 때 1번(버전이 바뀐 뒤 처음 켤 때만): 이미 올라간 파티 카드의 버튼 줄을 지금 버튼(📣 멤버 전체 태그·📁 닫기)으로 맞춤.
    닫힌(보관된) 스레드는 다시 열지 않고 건너뜀 — 그런 카드는 알림·시각 수정 등으로 카드가 갱신될 때 새 버튼이 붙음. 바꾼 개수."""
    if bot.DRY:
        return 0
    st, r = _st()
    if st.get("group", {}).get("cards_v", 0) >= CARD_V:
        return 0
    n = 0
    for pid, p in list(r["parties"].items()):
        if not p.get("msg") or not p.get("ch") or next_at(cfg, p) + 2 * DAY < now_ms():
            continue  # 지난 기록은 곧 정리돼서 건너뜀
        try:
            if bot.api("PATCH", f"/channels/{p['ch']}/messages/{p['msg']}", {"components": card(cfg, pid, p)["components"]}) is not None:
                n += 1
                if p.get("parent") and not p.get("room"):  # 예전 카드도 한 번 고정
                    pin_card(p["ch"], p["msg"], lambda t, m, path: bot.api(m, path))
        except RuntimeError as e:
            if "50083" not in str(e):
                bot.log(f"카드 버튼 갱신 실패 ({str(e)[:80]})")
        except (KeyError, TypeError, ValueError) as e:  # 옛 기록 한 건이 이상해도 나머지는 계속
            bot.log(f"카드 버튼 갱신 건너뜀 {pid} ({e!r})")
    st = bot.load_state()
    st.setdefault("group", {})["cards_v"] = CARD_V
    bot.save_state(st)
    if n:
        bot.log(f"파티 카드 버튼 갱신: {n}개")
    return n


def subscribe(cfg, pid, uid, on=True):
    st, r = _st()
    p = r["parties"].get(pid)
    if not p:
        return "지난 기록이라 더 이상 알림이 없어요."
    if on and not in_party(p, uid):
        return "이 파티원만 알림을 받을 수 있어요."
    subs = p.setdefault("subs", [])
    if on and uid not in subs:
        subs.append(uid)
        track(st, "subs", [uid], actor=uid)
    elif not on and uid in subs:
        subs.remove(uid)
    bot.save_state(st)
    _edit_card(cfg, pid, p)
    return (f"🔔 {when(next_at(cfg, p))}에 이 채널에서 멘션으로 알려 드릴게요." if on
            else "🔕 이 파티 알림을 껐어요.")


def set_time(cfg, pid, uid, roles, text, now=None):
    st, r = _st()
    p = r["parties"].get(pid)
    if not p:
        return "지난 기록이에요."
    if not can_edit(cfg, p, uid, roles):
        return "기록한 사람·파티원·운영진만 고칠 수 있어요."
    at = parse_at(text, now)
    if at is None:
        return "시각을 못 알아봤어요. 예: `21:30`, `어제 21:30`, `12/8 21:30`, `30분전`"
    p["at"], p["sent"] = at, False
    bot.save_state(st)
    _edit_card(cfg, pid, p)
    refresh_board(cfg, now=now)
    renamed = _retitle(cfg, p)
    return (f"입장 시각을 {when(at)}로 고쳤어요. 다시 입장 가능: {when(next_at(cfg, p))}부터"
            + ("" if renamed else "\n-# 제목은 디스코드 이름 변경 제한 때문에 못 바꿨어요. 잠시 뒤 다시 고치면 바뀌어요."))


def _retitle(cfg, p):
    """시각이 바뀌면 파티 스레드 이름과 분배글 제목도 새 시각으로. 디스코드는 스레드 이름을 10분에 2번까지만 바꿀 수 있어
    제한에 걸리면 기다리지 않고 포기(False). 바꿀 게 없거나 성공하면 True."""
    if bot.DRY:
        return True
    ok = True
    items = []
    if p.get("parent") and p.get("ch") and not p.get("room"):  # 대화방 이름은 사람이 정한 그대로
        items.append((p["ch"], f"{label(cfg, p['raid'])} {when(p['at'])} 파티"))
    if p.get("post"):
        items.append((p["post"], f"{label(cfg, p['raid'])} {when(p['at'])} 분배"))
    for tid, name in items:
        try:
            bot.thread_call(tid, "PATCH", f"/channels/{tid}", {"name": name[:100]}, wait429=False)
        except RuntimeError as e:
            bot.log(f"스레드 이름 변경 실패 ({str(e)[:80]})")
            ok = False
    return ok


def delete(cfg, pid, uid, roles):
    """'내 기록 빼기': 누른 사람만 파티 기록에서 빠짐. 다른 파티원 기록(쿨타임)은 그대로.
    마지막 한 명까지 빠지면 카드도 지움. 파티원이 아닌 운영진이 누르면 잘못 만든 기록으로 보고 파티 전체를 지움."""
    st, r = _st()
    p = r["parties"].get(pid)
    if not p:
        return "이미 없는 기록이에요."
    staff = bool(set(cfg["staff_role_ids"]) & set(roles or []))
    if in_party(p, uid):
        if p.get("subs") and uid in p["subs"]:
            p["subs"].remove(uid)
        p.setdefault("out", []).append(uid)  # 카드에 '빠짐'으로 표시
        if p["members"] == "all":
            whole = False
        else:
            p["members"].remove(uid)
            whole = not p["members"]
        note = "내 기록만 뺐어요. 다른 파티원 기록은 그대로예요."
    elif staff:
        whole = True
        note = "파티 전체 기록을 지웠어요. (운영진)"
    else:
        return "이 파티 기록에 없어요."
    if whole:
        r["parties"].pop(pid)
        if p["members"] == []:
            note = "내 기록을 뺐어요. 남은 파티원이 없어 카드도 지웠어요."
    bot.save_state(st)
    if whole:
        if not bot.DRY:
            _remove_card(p)
    else:
        _edit_card(cfg, pid, p)
    refresh_board(cfg)
    return note


def add_members(cfg, pid, uid, roles, ids, now=None):
    """카드의 [➕ 인원 추가]: 빠진 사람을 나중에 파티에 넣음. 파티 스레드에 초대하고 카드·쿨타임·일정에 반영.
    이미 같은 레이드 쿨타임 중인 사람은 중복 기록을 막기 위해 제외하고 안내."""
    st, r = _st()
    p = r["parties"].get(pid)
    if not p:
        return "이미 없는 기록이에요."
    if p["members"] == "all":
        return "길드 전체 기록에는 사람을 추가할 수 없어요."
    if not can_edit(cfg, p, uid, roles):
        return "기록한 사람·파티원·운영진만 추가할 수 있어요."
    new = [u for u in dict.fromkeys(str(i) for i in ids) if u not in p["members"]]
    if not new:
        return "추가할 새 사람이 없어요. 이미 파티원이거나 고르지 않았어요."
    others = {k: q for k, q in r["parties"].items() if k != pid}
    ok, skipped = [], []
    for u in new:
        if clash(cfg, others, p["raid"], [u], p["at"]):
            skipped.append(u)
        else:
            ok.append(u)
    room = 25 - len(p["members"])
    skipped += [f for f in ok[max(room, 0):]]
    ok = ok[:max(room, 0)]
    lines = []
    if ok:
        p["members"].extend(ok)
        p["out"] = [u for u in p.get("out", []) if u not in ok]
        track(st, "record", ok, p["raid"], now, actor=uid)
        r["usage"][-1]["k"] = "add"
        bot.save_state(st)
        if not bot.DRY:
            for u in ok:
                try:
                    bot.thread_call(p["ch"], "PUT", f"/channels/{p['ch']}/thread-members/{u}")
                except RuntimeError as e:
                    bot.log(f"파티 스레드 멤버 추가 실패 ({str(e)[:80]})")
        _edit_card(cfg, pid, p)
        refresh_board(cfg, now=now)
        lines.append("추가했어요: " + " ".join(f"<@{u}>" for u in ok)
                     + f"\n다시 입장 가능: {when(next_at(cfg, p))}부터")
    if skipped:
        lines.append("못 넣었어요 (이미 같은 레이드 쿨타임 중이거나 파티가 25명): " + " ".join(f"<@{u}>" for u in skipped))
    return "\n".join(lines)


def _remove_card(p):
    """기록이 지워진 뒤(저장 먼저) 카드 정리. 파티 스레드면 스레드째 삭제, 안 되면(권한 등) 카드만 지우고 스레드 보관.
    비공개 대화방 안의 카드면 카드만 지움 (방은 대화용이라 남김)."""
    if p.get("parent") and not p.get("room"):
        try:
            bot.api("DELETE", f"/channels/{p['ch']}")
            return
        except RuntimeError as e:
            bot.log(f"파티 스레드 삭제 실패 → 카드만 지우고 보관 ({str(e)[:80]})")
    if not p.get("msg"):
        return
    try:
        bot.thread_call(p["ch"], "DELETE", f"/channels/{p['ch']}/messages/{p['msg']}")
        if p.get("parent") and not p.get("room"):
            bot.api("PATCH", f"/channels/{p['ch']}", {"archived": True})
    except RuntimeError:
        pass


# ---------- 아이템 추첨 ----------
# 나누기 어려운 드랍템(장비 1개 등)을 같이 간 사람 중 무작위로 1명(또는 n명)에게.
# 결과는 그 자리(파티 스레드 / 명령을 쓴 채널)에 모두 보이게 올려 공정성을 확인할 수 있게 하고, 멘션 알림은 보내지 않음.

DRAW_MAX = 100  # 역할 전체 추첨(길드원 60명 안팎)까지


def pick(pool, n, rng=None):
    """pool에서 겹치지 않게 n명. 운영체제 난수(SystemRandom)라 시각·순서로 결과를 맞힐 수 없음."""
    import random
    return (rng or random.SystemRandom()).sample(list(pool), min(n, len(pool)))


def parse_count(text):
    """당첨 인원 입력. 비우면 1. 숫자가 아니거나 1보다 작으면 None."""
    s = re.sub(r"[^\d]", "", text or "")
    if not (text or "").strip():
        return 1
    return int(s) if s and int(s) >= 1 else None


def draw_text(item, pool, winners, by, now):
    names = lambda us: " ".join(f"<@{u}>" for u in us)  # noqa: E731
    who = f"대상 {len(pool)}명: {names(pool)}" if len(pool) <= 30 else f"대상 {len(pool)}명"  # 많으면 글이 잘리지 않게 인원만
    return (f"🎲 **{item}** 추첨 결과\n"
            f"당첨: {names(winners)}\n"
            f"-# {who} · 뽑은 사람 <@{by}> · {when(now)}")[:1990]


def match_names(members, text):
    """/추첨 이름 칸: 띄어쓰기·쉼표로 나눈 이름을 서버 멤버와 맞춤 (봇 제외, 대소문자·띄어쓰기 무시).
    서버 닉 '표웅식/나로/18N'의 앞부분(닉)이 같으면 그 사람, 아니면 닉·표시이름·계정명 안에 들어 있는 사람.
    (사람 ID 목록, 안내할 문제 목록)"""
    norm = lambda x: re.sub(r"\s+", "", (x or "")).lower()  # noqa: E731
    people = []
    for m in members:
        if m.get("bot"):
            continue
        names = [m.get("nick"), m.get("global_name"), m.get("username")]
        short = [norm(n.split("/")[0]) for n in names if n]
        people.append((str(m["id"]), m.get("nick") or m.get("global_name") or m.get("username") or str(m["id"]),
                       short, [norm(n) for n in names if n]))
    ids, problems = [], []
    for tok in dict.fromkeys(norm(t) for t in re.split(r"[,\s]+", text or "")):
        if not tok:
            continue
        hit = [p for p in people if tok in p[2]] or [p for p in people if any(tok in n for n in p[3])]
        if not hit:
            problems.append(f"· '{tok}': 서버에서 못 찾았어요")
        elif len(hit) > 1:
            problems.append(f"· '{tok}': {len(hit)}명이 해당돼요 ({', '.join(p[1] for p in hit[:5])}) 조금 더 적어 주세요")
        else:
            ids.append(hit[0][0])
    return list(dict.fromkeys(ids)), problems


def _draw_check(item, pool, n):
    item = re.sub(r"\s+", " ", (item or "").strip())[:60]
    if not item:
        return None, None, "무엇을 추첨할지 아이템 이름을 적어 주세요."
    if n is None:
        return None, None, "당첨 인원은 1 이상의 숫자로 적어 주세요."
    if len(pool) < 2:
        return None, None, "추첨하려면 대상이 2명 이상이어야 해요."
    if n >= len(pool):
        return None, None, f"대상이 {len(pool)}명이라 당첨 인원은 {len(pool) - 1}명까지 정할 수 있어요."
    return item, n, None


def draw(cfg, pid, uid, roles, item, count_text, now=None, rng=None):
    """입장 카드의 [🎲 아이템 추첨]. 대상 = 지금 파티원('내 기록 빼기'로 빠진 사람 제외). 결과는 파티 스레드에 게시."""
    now = now or now_ms()
    st, r = _st()
    p = r["parties"].get(pid)
    if not p:
        return "이미 없는 기록이에요."
    if p["members"] == "all":
        return "길드 전체 기록에서는 추첨할 수 없어요. `/추첨`으로 대상을 골라 주세요."
    if not can_edit(cfg, p, uid, roles):
        return "이 파티원이나 운영진만 추첨할 수 있어요."
    pool = list(p["members"])
    item, n, err = _draw_check(item, pool, parse_count(count_text))
    if err:
        return err
    winners = pick(pool, n, rng)
    if not bot.DRY:  # 게시가 실패하면 기록도 남기지 않음 (안 보이는 결과가 남지 않게)
        bot.thread_call(p["ch"], "POST", f"/channels/{p['ch']}/messages",
                        {"content": draw_text(item, pool, winners, uid, now), "allowed_mentions": {"parse": []}})
    p.setdefault("draws", []).append({"item": item, "pool": pool, "win": winners, "by": uid, "at": now})
    p["draws"] = p["draws"][-20:]
    bot.save_state(st)
    bot.log(f"아이템 추첨: {pid}")
    return f"추첨했어요. 결과는 <#{p['ch']}>에 모두 보이게 올렸어요."


DRAW_NEXT = [{"type": 1, "components": [
    {"type": 2, "style": 2, "custom_id": "dr:next", "label": "아이템 추첨하기", "emoji": {"name": "🎲"}}]}]


def move_draw_button(ch, mid):
    """추첨 채널에서 [🎲 아이템 추첨하기] 버튼은 항상 마지막 추첨 글에만: 새 결과에 달고, 앞 글에서는 뗌.
    앞 글에서 못 뗐으면(일시 오류) 그 글 번호를 남겨 두고 다음 추첨 때 다시 뗌. 채널은 최근 50곳까지만 기억."""
    if not mid:
        return
    st = bot.load_state()
    last = st.setdefault("group", {}).setdefault("draw_last", {})
    stale = last.pop(str(ch), None)  # 뗄 글들: 문자열 하나 또는 목록
    stale = [stale] if isinstance(stale, str) else list(stale or [])
    left = []
    for old in stale:
        if old == str(mid):
            continue
        try:
            bot.thread_call(str(ch), "PATCH", f"/channels/{ch}/messages/{old}", {"components": []})  # 404면 이미 없음
        except RuntimeError as e:
            bot.log(f"이전 추첨 버튼 떼기 실패 ({str(e)[:80]})")
            left.append(old)
    last[str(ch)] = [str(mid)] + left[:3] if left else str(mid)
    for k in list(last)[:-50]:
        last.pop(k)
    bot.save_state(st)


def draw_free(cfg, ch, uid, members, item, count_text, now=None, rng=None):
    """/추첨: 입장 기록 없이 대상을 직접 골라 추첨(길드대항전·혼테일 등). 결과는 명령을 쓴 채널에 게시."""
    now = now or now_ms()
    pool = list(dict.fromkeys(str(u) for u in members))[:DRAW_MAX]
    item, n, err = _draw_check(item, pool, parse_count(count_text))
    if err:
        return err
    winners = pick(pool, n, rng)
    if not bot.DRY:
        msg = bot.thread_call(str(ch), "POST", f"/channels/{ch}/messages",
                              {"content": draw_text(item, pool, winners, uid, now), "allowed_mentions": {"parse": []},
                               "components": DRAW_NEXT})
        move_draw_button(ch, (msg or {}).get("id"))
    bot.log("아이템 추첨(/추첨)")
    return "추첨했어요. 결과는 이 채널에 모두 보이게 올렸어요."


# ---------- 분배금 포럼 글 ----------

def forum_for(cfg, key):
    """레이드에 맞는 분배금 포럼과 태그 목록. 포럼 이름에 레이드 이모지·이름이 있으면 그 포럼,
    없으면 '기타' 포럼. (포럼 정보, 붙일 태그 ID 목록) 또는 (None, [])."""
    r = raid(cfg, key)
    forums = [f for f in (bot.api("GET", f"/channels/{fid}")
                          for fid in (cfg.get("distribute", {}).get("forum_channel_ids") or cfg["forum_channel_ids"])) if f]
    f = (next((f for f in forums if r["emoji"] and r["emoji"] in f.get("name", "")), None)
         or next((f for f in forums if r["name"] in f.get("name", "")), None)
         or next((f for f in forums if "기타" in f.get("name", "")), None))
    if not f:
        return None, []
    tags = f.get("available_tags", [])
    kws = cfg.get("unpaid_tag_keywords", ["미지급", "일부지급"])
    unpaid = next((t["id"] for t in tags if kws[0] in t["name"]), None)
    kind = next((t["id"] for t in tags if (r["emoji"] and r["emoji"] in t["name"]) or r["name"] in t["name"]), None)
    return f, [t for t in (unpaid, kind) if t]


POST_FIELDS = (("drop", "드랍템"), ("guests", "외부인"), ("split", "나누는 인원"), ("each", "1인당 분배금"), ("memo", "메모"))


def guests(f):
    """외부인 칸: 쉼표·줄바꿈으로 구분한 이름 (디스코드에 없는 용병 등). 최대 10명, 이름 30자."""
    out = []
    for g in re.split(r"[,，\n]+", (f or {}).get("guests") or ""):
        g = re.sub(r"[<>@`*_~|]", "", g).strip()[:30]
        if g and g not in out:
            out.append(g)
    return out[:10]


def targets(others, f):
    """체크리스트 대상: 태그한 사람 + 외부인('x:이름')."""
    return list(others) + [f"x:{g}" for g in guests(f)]
FEE = 5  # 기본 판매 수수료(%). 상점 판매는 0


def money(text):
    """'1200만', '1억 2000만', '12.5만', '1,200,000', '300' → 메소 정수. 못 읽으면 None.
    단위 없이 1만 미만 숫자는 '만' 단위로 봄 (예: 1200 → 1200만)."""
    t = text.replace(",", "").replace(" ", "")
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)억)?(?:(\d+(?:\.\d+)?)만)?(?:(\d+(?:\.\d+)?)천)?(\d+)?(?:메소|원)?", t)
    if not m or not any(m.groups()):
        return None
    eok, man, chun, rest = (float(x) if x else 0 for x in m.groups())
    if not (eok or man or chun) and rest < 10000:
        rest *= 10000
    return int(eok * 1e8 + man * 1e4 + chun * 1e3 + rest)


def meso(v):
    """메소를 읽기 쉽게: 2280000 → '228만', 1234567 → '123만 4,567', 1.2억 → '1억 2000만'."""
    eok, r = divmod(int(v), 10 ** 8)
    man, rest = divmod(r, 10 ** 4)
    out = (f"{eok}억 " if eok else "") + (f"{man}만 " if man else "") + (f"{rest:,}" if rest or not (eok or man) else "")
    return out.strip()


def calc(drop, n):
    """드랍템 한 줄에 하나: '아이템 금액' (수수료 5%) / '아이템 금액 상점' (0%) / '아이템 금액 3%' (직접 지정).
    (본문 줄 목록, 수수료 뺀 합계, 1인당 금액). 금액이 없는 줄은 '금액 미정'으로 두고 합계에서 뺌."""
    lines, total = [], 0
    for raw in (drop or "").splitlines():
        line = raw.strip().lstrip("-·•*").strip()
        if not line:
            continue
        fee = FEE
        shop = re.search(r"\(?상점(?:판매)?\)?", line)
        if shop:
            fee, line = 0, (line[:shop.start()] + line[shop.end():]).strip()
        pm = re.search(r"(\d+(?:\.\d+)?)\s*%", line)
        if pm:
            fee, line = float(pm[1]), (line[:pm.start()] + line[pm.end():]).strip()
        # 마지막 단어가 금액. 그 앞 단어가 억/만/천으로 끝나면 같이 묶음 (예: '1억 2000만', '장공 10 5000만')
        words, amt, name = line.split(), None, line
        if len(words) >= 2 and money(words[-1]) is not None:
            k = len(words) - 1
            while k > 1 and re.fullmatch(r"[\d.,]+[억만천]", words[k - 1]):
                k -= 1
            amt, name = money("".join(words[k:])), " ".join(words[:k])
        if amt is None:
            lines.append(f"· {name} (금액 미정)")
            continue
        net = int(amt * (100 - fee) / 100)
        total += net
        tag = "상점" if shop and fee == 0 else f"수수료 {fee:g}%"
        lines.append(f"· {name} {meso(amt)} ({tag}) → {meso(net)}")
    each = total // n if total and n else 0
    return lines, total, each


def post_body(cfg, p, uid, f):
    """분배글 본문. 드랍템 금액으로 수수료(기본 5%, 상점 0)를 빼고 파티 인원수로 나눈 1인당 금액을 계산.
    1인당을 직접 적으면 그 값을 씀. 사람마다 금액이 다르면 메모에. 빈 칸은 '미정'."""
    others = [u for u in p["members"] if u != uid]
    head = f"💰 **{label(cfg, p['raid'])} 분배금** · 입장 {when(p['at'])}"
    return _body(head, uid, others, f, "카드의 [📝 분배글]을 다시 눌러"), others


def _body(head, uid, others, f, how):
    gs = guests(f)
    n = len(others) + len(gs) + 1  # 기본: 정산하는 사람 + 태그된 사람 + 외부인
    m = re.search(r"\d+", f.get("split") or "")
    custom = bool(m) and 0 < int(m[0]) <= 100
    if custom:  # 외부인(태그 안 된 손님)이 있으면 나누는 인원을 직접 지정
        n = int(m[0])
    items, total, each = calc(f.get("drop"), n)
    lines = [head, f"정산: <@{uid}>"]
    lines.append("드랍템:" + ("" if items else " 미정"))
    lines += items
    if total:
        lines.append(f"합계(수수료 뺀 금액): **{meso(total)}** ÷ 나누는 인원 {n}명"
                     + (" (직접 지정)" if custom else ""))
    own = (f.get("each") or "").strip()
    lines.append("1인당 분배금: " + (f"**{own}**" if own else f"**{meso(each)}** (자동 계산)" if each else "미정"))
    memo = (f.get("memo") or "").strip()
    lines.append(f"메모: {memo}" if memo else "메모: -")
    lines += ["받을 사람: " + " ".join(f"<@{u}>" for u in others) + (" · 외부: " + ", ".join(gs) if gs else ""),
              f"-# 봇이 대신 올린 글이에요. 내용은 정산하는 사람이 {how} 고칠 수 있어요. "
              "사람마다 금액이 다르면 메모에 적고, 보낸 뒤 아래 [이름 보냄]을 눌러 주세요."]
    return "\n".join(lines)[:1990]


def post_fields(pid):
    """분배글 입력창에 미리 채울 값 (이미 글이 있으면 그 내용)."""
    _, r = _st()
    return dict((r["parties"].get(pid) or {}).get("post_f") or {})


def make_post(cfg, pid, uid, roles, fields=None):
    """입장 카드의 '분배글'. 파티당 1개. 이미 있으면 올린 사람·운영진은 내용을 고치고, 다른 사람은 링크만."""
    fields = {k: (fields or {}).get(k, "") for k, _ in POST_FIELDS}
    st, r = _st()
    p = r["parties"].get(pid)
    if not p:
        return "지난 기록이라 분배글을 만들 수 없어요. 분배금 포럼에 직접 올려 주세요."
    staff = bool(set(cfg["staff_role_ids"]) & set(roles or []))
    if p.get("post"):
        tid = p["post"]
        if uid != p.get("post_by") and not staff:
            return f"이미 만든 분배글이 있어요: <#{tid}> (내용은 올린 사람 <@{p.get('post_by')}>·운영진만 고칠 수 있어요)"
        content, _ = post_body(cfg, p, p.get("post_by") or uid, fields)
        if not bot.DRY:
            try:
                bot.thread_call(tid, "PATCH", f"/channels/{tid}/messages/{tid}",
                                {"content": content, "allowed_mentions": {"parse": []}})
            except RuntimeError as e:
                return f"분배글을 못 고쳤어요: {str(e)[:120]}"
        p["post_f"] = fields
        bot.save_state(st)
        bot.dist_retarget(cfg, tid, targets([u for u in p["members"] if u != (p.get("post_by") or uid)], fields))
        return f"✏️ 분배글 내용을 고쳤어요: <#{tid}>"
    if p["members"] == "all":
        return "길드 전체 레이드는 받는 사람이 정해져 있지 않아 분배글을 직접 올려 주세요."
    if not can_edit(cfg, p, uid, roles):
        return "기록한 사람·파티원·운영진만 분배글을 만들 수 있어요."
    content, others = post_body(cfg, p, uid, fields)
    if not targets(others, fields):
        return "같이 간 파티원이 없어 분배글을 만들 필요가 없어요."
    forum, tags = forum_for(cfg, p["raid"])
    if not forum:
        return "이 레이드의 분배금 포럼을 못 찾았어요. 운영진에게 알려 주세요."
    title = f"{label(cfg, p['raid'])} {when(p['at'])} 분배"
    if bot.DRY:
        bot.log(f"분배글 미리보기 ({forum.get('name')}): {title}\n{content}")
        return "미리보기 모드라 글을 올리지 않았어요."
    tid, err = _create(st, forum, tags, title, content, uid, targets(others, fields))
    if err:
        return err
    p["post"], p["post_by"], p["post_f"] = tid, uid, fields
    bot.save_state(st)
    _edit_card(cfg, pid, p)
    bot.log(f"분배글 게시: {p['raid']} {tid}")
    return (f"📝 분배글을 올렸어요: <#{tid}>\n-# 곧 체크리스트가 달려요. "
            "금액이 바뀌면 카드의 [📝 분배글]을 다시 눌러 고쳐 주세요.")


def _create(st, forum, tags, title, content, uid, others, components=None):
    """포럼에 봇이 글을 올리고 분배 체크리스트(epilogue_bot.distribute)에 등록 (글쓴이 = uid, 대상 = others).
    (글 ID, 오류 안내). st는 호출한 쪽이 저장."""
    msg = {"content": content, "allowed_mentions": {"parse": []}}
    if components:
        msg["components"] = components
    try:
        th = bot.api("POST", f"/channels/{forum['id']}/threads",
                     {"name": title[:100], "applied_tags": tags[:5], "message": msg})
    except RuntimeError as e:
        bot.log(f"분배글 게시 실패 ({str(e)[:120]})")
        if " 403 " in str(e):
            return None, "봇에게 분배금 포럼 글쓰기 권한이 없어요. 운영진에게 알려 주세요."
        return None, f"분배글을 못 올렸어요: {str(e)[:120]}"
    tid = th["id"]
    st.setdefault("dist", {}).setdefault("threads", {})[tid] = {
        "forum": forum["id"], "new": True, "owner": uid, "ids": others}
    return tid, None


# ---------- 기타 분배 (/기타분배: 입장 카드가 없는 길드대항전·네오도쿄·웨딩파퀘 등) ----------

DEFAULT_EXTRA = [
    {"key": "war", "name": "길드대항전", "emoji": "⚔️"},
    {"key": "neotokyo", "name": "네오도쿄", "emoji": "🗼"},
    {"key": "wedding", "name": "웨딩파퀘", "emoji": "💍"},
    {"key": "etc", "name": "기타", "emoji": "📦"},
]


def extras(cfg):
    """기타 분배글로 올릴 수 있는 콘텐츠. 입장 기록 레이드(자쿰·크림슨우드·두꺼비·말레이시아·네오도쿄…)를 먼저, 그다음 설정/기본 기타 목록
    (길드대항전·웨딩파퀘·기타)을 붙임. 같은 key는 레이드가 우선."""
    out = {k: {"key": k, "name": r["name"], "emoji": r.get("emoji", ""), "raid": True} for k, r in active(cfg).items()}
    for x in (cfg.get("extra_dist") or DEFAULT_EXTRA):
        out.setdefault(x["key"], x)
    return out


def extra_forum(cfg, key):
    """'기타' 이름이 든 분배금 포럼과 붙일 태그(미지급 + 콘텐츠 태그). 콘텐츠 태그는 이모지나 이름으로 찾음."""
    x = extras(cfg)[key]
    if x.get("raid"):  # 레이드 콘텐츠는 그 레이드 분배금 포럼(없으면 기타 포럼)
        f, tags = forum_for(cfg, key)
        if f and len(tags) < 2:  # 맞는 콘텐츠 태그가 없으면 '기타' 태그 (예: 네오도쿄)
            g = next((t["id"] for t in f.get("available_tags", []) if t["name"].strip() == "기타"), None)
            tags = tags + ([g] if g else [])
        return f, tags
    forums = [f for f in (bot.api("GET", f"/channels/{fid}")
                          for fid in (cfg.get("distribute", {}).get("forum_channel_ids") or cfg["forum_channel_ids"])) if f]
    f = next((f for f in forums if "기타" in f.get("name", "")), None)
    if not f:
        return None, []
    tags = f.get("available_tags", [])
    kws = cfg.get("unpaid_tag_keywords", ["미지급", "일부지급"])
    unpaid = next((t["id"] for t in tags if kws[0] in t["name"]), None)
    em = x["emoji"].replace("\ufe0f", "")
    kind = (next((t["id"] for t in tags if (em and em in t["name"].replace("\ufe0f", ""))
                  or x["name"] in t["name"] or (t["name"].strip() and t["name"].strip() in x["name"])), None)
            or next((t["id"] for t in tags if t["name"].strip() == "기타"), None))  # 맞는 태그가 없으면 '기타' 태그
    return f, [t for t in (unpaid, kind) if t]


def extra_head(cfg, key, now=None):
    x = extras(cfg)[key]
    t = kst(now or now_ms())
    return f"{x['emoji']} {x['name']}", f"{t.month}/{t.day}({WD[t.weekday()]})"


EDIT_BTN = [{"type": 1, "components": [
    {"type": 2, "style": 2, "custom_id": "xdist:edit", "label": "내용 고치기", "emoji": {"name": "✏️"}}]}]


def extra_post(cfg, key, uid, members, fields, now=None, src=None):
    """/기타분배: 고른 사람(나 제외)을 받을 사람으로 기타-분배금 포럼에 글. 계산기·체크리스트는 입장 카드와 같음."""
    if key not in extras(cfg):
        return "모르는 콘텐츠예요."
    others = [u for u in dict.fromkeys(str(m) for m in members) if u != uid][:40]
    fields = {k: (fields or {}).get(k, "") for k, _ in POST_FIELDS}
    if not targets(others, fields):
        return "받을 사람을 1명 이상 골라 주세요. (나는 자동으로 빠져요)"
    name, day = extra_head(cfg, key, now)
    content = _body(f"💰 **{name} 분배금** · {day}", uid, others, fields, "글의 [✏️ 내용 고치기]를 눌러")
    forum, tags = extra_forum(cfg, key)
    if not forum:
        return "기타-분배금 포럼을 못 찾았어요. 운영진에게 알려 주세요."
    title = f"{name} {day} 분배"
    if bot.DRY:
        bot.log(f"기타 분배글 미리보기 ({forum.get('name')}): {title}\n{content}")
        return "미리보기 모드라 글을 올리지 않았어요."
    st, _ = _st()
    tid, err = _create(st, forum, tags, title, content, uid, targets(others, fields), EDIT_BTN)
    if err:
        return err
    st.setdefault("xdist", {})[tid] = {"key": key, "by": uid, "others": others, "f": fields, "day": day}
    if src:
        st["xdist"][tid]["src"] = str(src)
    for old in sorted(st["xdist"], key=int)[:-200]:  # 최근 200개만 보관
        st["xdist"].pop(old)
    bot.save_state(st)
    bot.log(f"기타 분배글 게시: {key} {tid}")
    return f"📝 분배글을 올렸어요: <#{tid}>\n-# 곧 체크리스트가 달려요. 금액이 바뀌면 글의 [✏️ 내용 고치기]를 눌러 주세요."


def extra_fields(tid):
    st, _ = _st()
    return dict((st.get("xdist", {}).get(str(tid)) or {}).get("f") or {})


def extra_edit(cfg, tid, uid, roles, fields):
    """기타 분배글의 [✏️ 내용 고치기]. 올린 사람·운영진만."""
    st, _ = _st()
    x = st.get("xdist", {}).get(str(tid))
    if not x:
        return "이 글은 봇이 더 이상 관리하지 않아요. 댓글로 적어 주세요."
    if uid != x["by"] and not set(cfg["staff_role_ids"]) & set(roles or []):
        return f"올린 사람 <@{x['by']}>·운영진만 고칠 수 있어요."
    fields = {k: (fields or {}).get(k, "") for k, _ in POST_FIELDS}
    name, _ = extra_head(cfg, x["key"])
    content = _body(f"💰 **{name} 분배금** · {x['day']}", x["by"], x["others"], fields, "글의 [✏️ 내용 고치기]를 눌러")
    if not bot.DRY:
        try:
            bot.thread_call(tid, "PATCH", f"/channels/{tid}/messages/{tid}",
                            {"content": content, "allowed_mentions": {"parse": []}, "components": EDIT_BTN})
        except RuntimeError as e:
            return f"분배글을 못 고쳤어요: {str(e)[:120]}"
    x["f"] = fields
    bot.save_state(st)
    bot.dist_retarget(cfg, tid, targets(x["others"], fields))
    return f"✏️ 분배글 내용을 고쳤어요: <#{tid}>"


def again(cfg, pid, uid, ch, now=None):
    """알림의 '같은 파티로 입장 기록'. 알림 구독도 이어받음."""
    _, r = _st()
    p = r["parties"].get(pid)
    if not p:
        return False, "지난 기록이라 같은 파티를 찾을 수 없어요. 버튼판에서 새로 기록해 주세요."
    if p.get("parent") and not p.get("room") and p["members"] != "all" and str(ch) == p.get("ch"):
        return party_redo(cfg, p["ch"], uid, now=now)[:2]  # 파티 스레드의 알림 버튼: 새 글 없이 그 기록의 시각만 갱신
    ok, note = record(cfg, p["raid"], uid, [] if p["members"] == "all" else p["members"], ch, now=now)
    if ok:
        st, r = _st()
        npid = f"p{r['seq']}"
        newest = r["parties"][npid]
        newest["subs"] = [u for u in p.get("subs", []) if newest["members"] == "all" or u in newest["members"]]
        bot.save_state(st)
        _edit_card(cfg, npid, newest)
    return ok, note


def _raid_of(cfg, name):
    return next((k for k in conf(cfg)[1] if name.startswith(label(cfg, k) + " ")), None)


def party_redo(cfg, tid, uid, me=None, now=None):
    """카드의 [🔁 이 멤버로 다시 입장하기]: 기록이 아직 남아 있으면 카드·스레드·고정은 그대로 두고 입장 시각만 지금으로 바꿈
    (알림 신청자는 유지, 분배글 연결은 새 회차라 비움). 기록이 이미 정리됐으면 thread_again으로 새 카드.
    (성공 여부, 안내, 카드를 그 자리에서 고쳤는지)"""
    tid, uid = str(tid), str(uid)
    now = now or now_ms()
    st, r = _st()
    mine = [(k, q) for k, q in r["parties"].items() if q.get("ch") == tid and q.get("parent") and not q.get("room")]
    if not mine:
        ok, note = thread_again(cfg, tid, uid, me, now=now)
        return ok, note, False
    pid, p = mine[-1]
    if p["members"] == "all" or uid not in p["members"]:
        return False, "이 파티원만 누를 수 있어요.", True
    if next_at(cfg, p) > now:
        return False, (f"아직 입장할 수 없어요. 다시 입장 가능: **{when(next_at(cfg, p))}부터**"), True
    dup = clash(cfg, {k: q for k, q in r["parties"].items() if k != pid}, p["raid"], p["members"], now)
    if dup:
        return False, dup, True
    p["at"], p["sent"] = now, False
    p.pop("post", None)
    g = st.setdefault("group", {})
    for k in ("ask", "closed", "prompted", "snap"):
        (g.get(k) or {}).pop(tid, None)
    track(st, "record", [p["by"]] + p["members"], p["raid"], now, actor=uid)
    bot.save_state(st)
    _edit_card(cfg, pid, p)
    refresh_board(cfg, now=now)
    _retitle(cfg, p)
    return True, (f"{label(cfg, p['raid'])} 입장 시각을 {when(now)}로 바꿨어요. 같은 스레드·카드를 그대로 써요. "
                  f"다시 입장 가능: **{when(next_at(cfg, p))}부터**"), True


def thread_again(cfg, tid, uid, me=None, now=None):
    """일주일 지난 파티 스레드의 [✅ 이 멤버로 입장 기록]: 같은 스레드에 새 기록을 만들고 이름을 새 시각으로.
    (성공 여부, 안내)"""
    tid, uid = str(tid), str(uid)
    st, r = _st()
    mine = [q for q in r["parties"].values() if q.get("ch") == tid and q.get("parent") and not q.get("room")]
    p = mine[-1] if mine else (st.get("group", {}).get("snap") or {}).get(tid)
    if not p:  # 저장해 둔 기록이 없는 옛 스레드: 이름에서 레이드, 스레드에서 멤버
        try:
            th = bot.api("GET", f"/channels/{tid}") or {}
        except RuntimeError:
            th = {}
        key = _raid_of(cfg, str(th.get("name") or ""))
        if not key or not th.get("parent_id"):
            return False, "이 스레드의 레이드를 알 수 없어요. 버튼판에서 새로 기록해 주세요."
        p = {"raid": key, "parent": str(th["parent_id"]),
             "members": [u for u in thread_member_ids(cfg, tid, me) if u != str(me)]}
    if p["members"] == "all" or uid not in p["members"]:
        return False, "이 파티원만 누를 수 있어요."
    ok, note = record(cfg, p["raid"], uid, p["members"], p["parent"], now=now, reuse=tid)
    if ok:
        st, r = _st()
        npid = f"p{r['seq']}"
        new = r["parties"][npid]
        new["subs"] = [u for u in p.get("subs", []) if u in new["members"]]
        g = st.setdefault("group", {})
        for k in ("ask", "closed", "prompted", "snap"):
            (g.get(k) or {}).pop(tid, None)
        bot.save_state(st)
        _edit_card(cfg, npid, new)
        note = (f"{label(cfg, p['raid'])} 기록했어요. 이 스레드를 이어 써요. "
                f"다시 입장 가능: **{when(next_at(cfg, new))}부터**")
    return ok, note


# ---------- 주기 작업 ----------

def set_board(cfg, ch, msg):
    st, r = _st()
    r["board"] = {"ch": str(ch), "msg": str(msg), "day": None}
    bot.save_state(st)
    refresh_board(cfg, force=True)


def refresh_board(cfg, force=False, now=None):
    now = now or now_ms()
    st, r = _st()
    b = r.get("board")
    if not b or bot.DRY:
        return
    body = board(cfg)
    key = BOARD_VER + body["content"]  # 같으면 수정 생략
    if not force and b.get("last") == key:
        return
    try:
        bot.api("PATCH", f"/channels/{b['ch']}/messages/{b['msg']}", body)
    except RuntimeError as e:
        bot.log(f"주간 일정표 수정 실패 ({str(e)[:80]})")
        return
    b["last"] = key
    bot.save_state(st)


def due(cfg, now=None):
    """다시 입장 가능해진 파티에 알림 (1분마다). 🔔 누른 사람만 멘션, 카드에 답글로 1번."""
    if not conf(cfg)[0].get("enabled", True):
        return 0
    now = now or now_ms()
    st, r = _st()
    sent = 0
    changed = close_prompts(cfg, st, r, now)
    changed = quiet_archive(cfg, st, r, now) or changed
    changed = keep_open(cfg, st, r, now) or changed
    for pid, p in list(r["parties"].items()):
        t = next_at(cfg, p)
        if now - t > 2 * DAY:  # 지난 기록 정리
            if p.get("parent") and not p.get("room") and p["members"] != "all":  # 스레드의 '이 멤버로' 버튼용
                snap = st.setdefault("group", {}).setdefault("snap", {})
                snap[p["ch"]] = {k: p[k] for k in ("raid", "at", "members", "parent", "subs", "post") if k in p}
                for old in list(snap)[:-100]:
                    snap.pop(old)
            r["parties"].pop(pid)
            changed = True
            continue
        if p.get("sent") or t > now:
            continue
        p["sent"] = True
        changed = True
        if now - t > 6 * H:  # 봇이 오래 꺼져 있었으면 뒤늦은 알림 생략
            continue
        subs = p.get("subs", [])
        if not subs:
            continue  # 아무도 안 받으면 알림 메시지도 안 올림 (일정표에만 ✅)
        text = (f"🔔 **{label(cfg, p['raid'])}** 지금부터 다시 입장 가능해요 · 파티 {_who(p, cfg)} "
                f"(지난 입장 {when(p['at'])})\n" + " ".join(f"<@{u}>" for u in subs))
        comps = [{"type": 1, "components": [
            {"type": 2, "style": 3, "custom_id": f"raid:again:{pid}", "label": "같은 파티로 입장 기록", "emoji": {"name": "✅"}},
            {"type": 2, "style": 2, "custom_id": f"raid:pick:{p['raid']}", "label": "파티원 바꿔서 기록", "emoji": {"name": "👥"}}]}]
        body = {"content": text[:1990], "components": comps, "allowed_mentions": {"users": subs[:100]}}
        if p.get("msg"):
            body["message_reference"] = {"message_id": p["msg"], "fail_if_not_exists": False}
        bot.log(f"레이드 알림: {p['raid']} ({len(subs)}명)")
        if not bot.DRY:
            bot.thread_call(p["ch"], "POST", f"/channels/{p['ch']}/messages", body)
        track(st, "alerts", now=now)
        sent += 1
    n = kst(now)  # 월요일 10시 이후 첫 확인 때 지난주 사용 현황을 운영진 채널에 1번
    rep = cfg.get("report_channel_id")
    if rep and n.weekday() == 0 and n.hour >= 10 and r.get("stats_posted") != week_key(now) and r.get("stats"):
        r["stats_posted"] = week_key(now)
        changed = True
        if not bot.DRY:
            bot.api("POST", f"/channels/{rep}/messages", {
                "content": stats_text(cfg, now).replace(" (나에게만 보임)", " · 주간 요약"),
                "allowed_mentions": {"parse": []}})
    b = r.get("board")
    if b and b.get("day") != kst(now).date().isoformat():  # 날짜가 바뀌면 일정표 다시 그림
        b["day"] = kst(now).date().isoformat()
        changed = True
    if changed:
        bot.save_state(st)
        refresh_board(cfg, now=now)
    return sent


# ---------- 월간 달력 이미지 ----------

def month_events(cfg, parties, year, month, uid=None):
    """해당 달의 (일, 시각 ms, 레이드키, 예상 여부). 7일 레이드는 매주 같은 시각으로 가정한 예상치 포함.
    자쿰처럼 매일 하는 레이드는 다음 1번만 (파티가 매번 달라 예상이 의미 없음)."""
    first = datetime(year, month, 1, tzinfo=KST)
    nxt = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=KST)
    lo, hi = int(first.timestamp() * 1000), int(nxt.timestamp() * 1000)
    out, seen = [], set()
    shown = active(cfg)
    mine = [p for p in parties.values() if p["raid"] in shown and (not uid or in_party(p, uid))]
    for p in sorted(mine, key=lambda p: -p["at"]):
        hours = float(raid(cfg, p["raid"]).get("hours", 168))
        t, k = next_at(cfg, p), 0
        while t < hi:
            sig = (p["raid"], kst(t).date(), hm(t))
            if t >= lo and sig not in seen:
                seen.add(sig)
                out.append((kst(t).day, t, p["raid"], k > 0))
            if hours < 72:
                break
            t += int(hours * H)
            k += 1
    return sorted(out, key=lambda e: e[1])


def month_image(cfg, now=None, font_path=None, uid=None):
    """이번 달 달력 PNG (bytes). uid를 주면 그 사람이 낀 파티만. Pillow·한글 글꼴(fonts-noto-cjk) 필요."""
    import calendar
    import io
    from PIL import Image, ImageDraw, ImageFont
    now = now or now_ms()
    n = kst(now)
    year, month = n.year, n.month
    _, r = _st()
    ev = month_events(cfg, r["parties"], year, month, uid)
    fp = font_path or conf(cfg)[0].get("font", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
    fs, f, fb = (ImageFont.truetype(fp, s) for s in (13, 15, 20))
    cw, chh, top = 128, 96, 76
    weeks = calendar.Calendar(0).monthdayscalendar(year, month)
    im = Image.new("RGB", (cw * 7 + 20, top + 30 + chh * len(weeks) + 12), "#2b2d31")
    d = ImageDraw.Draw(im)
    d.text((12, 14), f"{year}년 {month}월 " + ("내 " if uid else "") + "레이드 입장 가능 일정", fill="#f2f3f5", font=fb)
    d.text((12, 46), "시각 = 그때부터 입장 가능 · 흐린 칸 = 매주 같은 시각으로 가정한 예상"
           + ("" if ev else " · 아직 기록된 입장이 없어요"), fill="#949ba4", font=fs)
    for i, w in enumerate(WD):
        d.rectangle([10 + i * cw, top, 10 + (i + 1) * cw, top + 30], fill="#1e1f22", outline="#3f4147")
        d.text((10 + i * cw + cw // 2 - 7, top + 6), w, fill="#f2f3f5", font=f)
    byday = {}
    for day, t, key, guess in ev:
        byday.setdefault(day, []).append((t, key, guess))
    for wi, week in enumerate(weeks):
        for di, day in enumerate(week):
            x, y = 10 + di * cw, top + 30 + wi * chh
            d.rectangle([x, y, x + cw, y + chh], outline="#3f4147")
            if not day:
                continue
            if day == n.day:
                d.rectangle([x + 1, y + 1, x + cw - 1, y + chh - 1], outline="#f0b232", width=2)
            d.text((x + 5, y + 3), str(day), fill="#dbdee1", font=fs)
            items = sorted(byday.get(day, []))
            for k, (t, key, guess) in enumerate(items):
                yy = y + 21 + k * 18
                if k == 3 and len(items) > 4:
                    d.text((x + 6, yy), f"+{len(items) - 3}개 더", fill="#949ba4", font=fs)
                    break
                rr = raid(cfg, key)
                col = rr.get("color", "#4e5058")
                d.rounded_rectangle([x + 4, yy, x + cw - 4, yy + 16], 3,
                                    fill="#3a3c42" if guess else col, outline=col)
                d.text((x + 8, yy), f"{hm(t)} {rr['name']}", fill="#b5bac1" if guess else "#ffffff", font=fs)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


# ---------- 소그룹 글 · 음성 후보 ----------

def group_forums(cfg):
    return {str(x) for x in (cfg.get("group", {}).get("forum_channel_ids") or [])}


def group_members(cfg, tid, limit=24):
    """소그룹-대화 글(스레드)에서 파티 후보를 모음: 첫 글에 태그된 사람 → 글쓴이 → 글에 댓글 단 사람 순서.
    봇 제외, 중복 제거. 서버 멤버 인텐트 없이 메시지 조회만 씀. 못 읽으면 빈 목록."""
    out = []

    def add(u):
        if u and not u.get("bot") and str(u["id"]) not in out:
            out.append(str(u["id"]))
    try:
        first = bot.api("GET", f"/channels/{tid}/messages/{tid}") or {}
    except RuntimeError as e:
        bot.log(f"소그룹 첫 글 읽기 실패 ({str(e)[:80]})")
        first = {}
    for u in first.get("mentions") or []:
        add(u)
    add(first.get("author"))
    try:
        for m in reversed(bot.api("GET", f"/channels/{tid}/messages?limit=100") or []):
            add(m.get("author"))
    except RuntimeError as e:
        bot.log(f"소그룹 댓글 읽기 실패 ({str(e)[:80]})")
    return out[:limit]


def group_buttons(cfg):
    """소그룹 글의 버튼 두 줄: 입장 기록·기타 분배글 / 멤버 도구·분배표 만들기 (한 줄에 5개까지라 나눔)."""
    first = [
        {"type": 2, "style": 1, "custom_id": "grp:rec", "label": "이 멤버로 입장 기록", "emoji": {"name": "🗓️"}},
        {"type": 2, "style": 2, "custom_id": "grp:xd", "label": "이 멤버로 기타 분배글", "emoji": {"name": "💰"}}]
    if private_channel(cfg):
        first.append({"type": 2, "style": 2, "custom_id": "grp:pv", "label": "이 멤버로 비공개 대화",
                      "emoji": {"name": "🔒"}})
    return [{"type": 1, "components": first}, {"type": 1, "components": tt_buttons()}]


def group_intro(cfg, tid):
    """새 소그룹 글에 봇이 자동으로 다는 안내+버튼. 반환: 성공 여부."""
    body = {"content": "-# 🧵 이 대화용 버튼이에요.", "flags": SILENT,
            "components": group_buttons(cfg), "allowed_mentions": {"parse": []}}
    try:
        bot.thread_call(tid, "POST", f"/channels/{tid}/messages", body)
        return True
    except RuntimeError as e:
        bot.log(f"소그룹 안내 버튼 달기 실패 ({str(e)[:100]})")
        return False


def private_channel(cfg):
    """소그룹 글에서 여는 비공개 대화가 들어갈 채널 (포럼 글 안엔 비공개 스레드를 못 만들어서 일반 채널에).
    config group.private_channel_id, 없으면 thread_tools.panel_parent_ids 첫 번째. 없으면 None."""
    g = cfg.get("group", {})
    if "private_channel_id" in g:
        return str(g["private_channel_id"] or "") or None
    ids = (cfg.get("thread_tools") or {}).get("panel_parent_ids") or []
    return str(ids[0]) if ids else None


def group_private(cfg, src, by, me=None):
    """[🔒 이 멤버로 비공개 대화]: 소그룹 글 후보(첫 글 태그·글쓴이·댓글러)를 비공개 대화 채널의 비공개 스레드에 바로 초대.
    알림은 사람당 1번: 버튼·고정은 아무도 없을 때 올리고, 초대는 조용히(quiet_add), 마지막에 멘션 한 번.
    같은 글에서 다시 누르면 새로 만들지 않고 기존 대화에 새 후보만 넣음. 반환: 누른 사람에게만 보일 안내."""
    ch = private_channel(cfg)
    if not ch:
        return "비공개 대화 채널이 설정돼 있지 않아요."
    by, src = str(by), str(src)
    ids = [u for u in dict.fromkeys([by] + group_members(cfg, src)) if u != str(me)]
    st = bot.load_state()
    priv = st.setdefault("group", {}).setdefault("private", {})
    tid = priv.get(src)
    if tid:
        try:
            alive = bot.api("GET", f"/channels/{tid}") is not None
        except RuntimeError:
            alive = True  # 확인 못 하면 있다고 보고 다시 만들지 않음
        if alive:
            inside = set(thread_member_ids(cfg, tid, me))
            new = [u for u in ids if u not in inside]
            if not new:
                return f"이미 열려 있어요: <#{tid}>"
            ok, bad = quiet_add(tid, new)
            ping(cfg, tid, by, [u for u in ok if u != by], again=True)
            return f"이미 열려 있는 <#{tid}>에 {len(ok)}명을 더 넣었어요." + (f" (못 넣음 {len(bad)}명)" if bad else "")
    try:
        name = (bot.api("GET", f"/channels/{src}") or {}).get("name") or "소그룹 대화"
    except RuntimeError:
        name = "소그룹 대화"

    def remember(tid):  # 스레드를 만들자마자 저장: 초대 중 오류·재시작이 나도 다시 눌렀을 때 대화가 두 개 안 생김
        st = bot.load_state()
        st.setdefault("group", {}).setdefault("private", {})[src] = tid
        bot.save_state(st)
    return open_private(cfg, ch, by, ids, name,
                        f"-# 🧵 <#{src}> 글에서 연 비공개 대화예요. 아래 버튼으로 멤버를 부르거나 더할 수 있어요.",
                        on_created=remember)[1]


def open_private(cfg, ch, by, ids, name, intro, on_created=None):
    """비공개 대화 채널(ch)에 비공개 스레드를 만들고 ids를 조용히 넣은 뒤 멘션 1번. (tid 또는 None, 안내)
    알림은 사람당 1번: 버튼·고정은 아무도 없을 때 올리고, 초대는 조용히(quiet_add), 마지막에 멘션 한 번."""
    by = str(by)
    try:
        th = bot.api("POST", f"/channels/{ch}/threads", {
            "name": f"🔒 {name}"[:100], "type": 12, "invitable": True, "auto_archive_duration": 10080})
    except RuntimeError as e:
        bot.log(f"비공개 대화 만들기 실패 ({str(e)[:100]})")
        return None, "비공개 대화를 만들지 못했어요. 봇에 그 채널의 비공개 스레드 만들기 권한이 있는지 확인해 주세요."
    tid = str(th["id"])
    st = bot.load_state()  # 만든 사람 기록: [🗑️ 방 삭제]는 만든 사람·운영진만
    rooms = st.setdefault("group", {}).setdefault("rooms", {})
    rooms[tid] = by
    for k in list(rooms)[:-500]:  # 오래된 것부터 정리
        rooms.pop(k)
    bot.save_state(st)
    if on_created:
        on_created(tid)
    tt_post_panel(cfg, tid, dict(tt_panel(cfg), content=intro))  # 아직 아무도 없을 때 올려서 버튼·고정 알림이 안 감
    ok, bad = quiet_add(tid, ids)
    ping(cfg, tid, by, [u for u in ok if u != by])
    bot.log(f"비공개 대화 생성: {len(ok)}명")
    return tid, (f"비공개 대화를 만들었어요: <#{tid}> ({len(ok)}명)"
                 + (f"\n못 넣은 사람 {len(bad)}명이 있어요." if bad else ""))


def pick_private(cfg, by, ids, me=None, name=None):
    """입장 기록 선택 화면의 [🔒 이 멤버로 비공개 대화]: 고른 사람 + 나를 비공개 대화 채널의 새 비공개 스레드에 초대.
    (포럼 글 없이 바로) 반환: 누른 사람에게만 보일 안내."""
    ch = private_channel(cfg)
    if not ch:
        return "비공개 대화 채널이 설정돼 있지 않아요."
    by = str(by)
    ids = [u for u in dict.fromkeys([by] + [str(u) for u in ids]) if u and u != str(me)]
    if len(ids) < 2:
        return "같이 대화할 사람을 한 명 이상 골라 주세요."
    _, note = open_private(cfg, ch, by, ids, name or "소규모 대화",
                           "-# 🧵 비공개 대화예요. 아래 버튼으로 멤버를 부르거나 더하고, 다녀와서 입장 기록·분배표를 만들 수 있어요.")
    return note


PV_NEW = "pv:new"  # 비공개 대화 채널에 고정된 [🔒 비공개 그룹방 만들기]


def pv_panel_body():
    return {"content": "🔒 **비공개 그룹방**\n아래 버튼으로 같이 대화할 사람을 고르면, 그 사람들만 보이는 방을 만들어 드려요.\n"
                       "-# 초대는 조용히 들어가고 알림은 한 번만 가요. 방 안에서 멤버 추가·빼기, 입장 기록, 분배표를 쓸 수 있어요.",
            "flags": SILENT, "allowed_mentions": {"parse": []},
            "components": [{"type": 1, "components": [
                {"type": 2, "style": 1, "custom_id": PV_NEW, "label": "비공개 그룹방 만들기", "emoji": {"name": "🔒"}}]}]}


def pv_ensure_panel(cfg, me):
    """반영 때 1번: 비공개 대화 채널에 [🔒 비공개 그룹방 만들기] 안내를 고정. 이미 있으면 문구·버튼만 맞추고 새로 올리지 않음.
    찾는 순서: 상태에 저장한 메시지 → 채널 고정 메시지 중 봇이 올린 pv:new. 반환: 'kept' | 'updated' | 'posted' | None(실패·꺼짐)."""
    ch = private_channel(cfg)
    if bot.DRY or not ch or not cfg.get("group", {}).get("private_panel", True):
        return None
    body = pv_panel_body()
    st = bot.load_state()
    g = st.setdefault("group", {})
    mid = None
    saved = (g.get("private_panel") or {})
    if saved.get("ch") == ch:
        try:
            m = bot.api("GET", f"/channels/{ch}/messages/{saved['mid']}")
            mid = m and str(m["id"])
        except RuntimeError:
            mid = None  # 지워졌으면 아래에서 고정 목록 확인 후 새로
    if not mid:
        try:
            pins = bot.api("GET", f"/channels/{ch}/pins") or []
        except RuntimeError as e:
            bot.log(f"비공개 대화 채널 고정 목록 실패 ({str(e)[:80]})")
            return None  # 못 읽으면 중복 위험이 있어 올리지 않음
        if isinstance(pins, dict):
            pins = [x.get("message", x) for x in pins.get("items") or []]
        for m in pins:
            comps = [c.get("custom_id") for r in m.get("components") or [] for c in r.get("components") or []]
            if str((m.get("author") or {}).get("id")) == str(me) and PV_NEW in comps:
                mid = str(m["id"])
                break
    if mid:
        g["private_panel"] = {"ch": ch, "mid": mid}
        bot.save_state(st)
        try:
            bot.api("PATCH", f"/channels/{ch}/messages/{mid}",
                    {"content": body["content"], "components": body["components"]})
            return "updated"
        except RuntimeError as e:
            bot.log(f"비공개 그룹방 안내 갱신 실패 ({str(e)[:80]})")
            return "kept"
    try:
        msg = bot.api("POST", f"/channels/{ch}/messages", body)
    except RuntimeError as e:
        bot.log(f"비공개 그룹방 안내 올리기 실패 — 봇에 그 채널 메시지 보내기 권한 필요 ({str(e)[:100]})")
        return None
    if not msg:  # 채널이 없으면(404) api가 None을 돌려줌
        bot.log("비공개 그룹방 안내 올리기 실패 — 비공개 대화 채널을 찾을 수 없어요 (group.private_channel_id 확인)")
        return None
    mid = str(msg["id"])
    g["private_panel"] = {"ch": ch, "mid": mid}
    bot.save_state(st)
    try:
        bot.api("PUT", f"/channels/{ch}/pins/{mid}")
    except RuntimeError as e:
        bot.log(f"비공개 그룹방 안내 고정 실패 ({str(e)[:80]})")
    else:
        drop_pin_notice(ch, mid)
    bot.log("비공개 그룹방 안내 올림")
    return "posted"


def ping(cfg, tid, by, ids, again=False):
    """초대된 사람에게 멘션 한 번 (메시지 1개 = 사람당 알림 1개). config group.private_ping=false면 안 보냄."""
    if not ids or not cfg.get("group", {}).get("private_ping", True) or bot.DRY:
        return
    ids = ids[:TAG_MAX]
    head = f"<@{by}>님이 " + ("이 대화에 초대했어요" if again else "비공개 대화를 열었어요")
    try:
        bot.thread_call(tid, "POST", f"/channels/{tid}/messages", {
            "content": head + "\n" + " ".join(f"<@{u}>" for u in ids),
            "allowed_mentions": {"parse": [], "users": ids}})
    except RuntimeError as e:
        bot.log(f"비공개 대화 멘션 실패 ({str(e)[:80]})")


# ---------- 스레드 멤버 도구 (📣 멤버 전체 태그 · ➕ 멤버 추가) ----------
# 소그룹 글·파티 스레드처럼 몇 명끼리 쓰는 스레드에서 버튼 한 번으로 그 스레드 멤버만 부르거나 사람을 더함.
# 멘션은 allowed_mentions로 그 멤버 ID만 허용해 @everyone·역할·스레드 밖 사람에게는 알림이 가지 않음.

TAG_MAX = 50  # 한 번에 부를 최대 인원 (소규모 스레드용, 메시지 2개 안쪽)


def tt_conf(cfg):
    c = cfg.get("thread_tools") or {}
    return {"who": c.get("who", "members"),  # members = 그 스레드 멤버만 누를 수 있음 / anyone = 누구나
            "parent_ids": {str(x) for x in (c.get("panel_parent_ids") or [])}}


def tt_buttons(rec=False):
    """스레드 도구 버튼 줄. rec=True(비공개 대화)면 [🗓️ 입장 기록]도 (소그룹 글은 위 줄에 이미 있어서 뺌)."""
    row = [{"type": 2, "style": 2, "custom_id": "tt:tag", "label": "멤버 전체 태그", "emoji": {"name": "📣"}},
            {"type": 2, "style": 2, "custom_id": "tt:add", "label": "멤버 추가", "emoji": {"name": "➕"}},
            {"type": 2, "style": 2, "custom_id": "tt:del", "label": "멤버 제외", "emoji": {"name": "➖"}},
            {"type": 2, "style": 1, "custom_id": "tt:dist", "label": "분배표 만들기", "emoji": {"name": "🧮"}}]
    if rec:
        row.append({"type": 2, "style": 1, "custom_id": "tt:rec", "label": "입장 기록", "emoji": {"name": "🗓️"}})
    return row


REJOIN = {"type": 2, "style": 3, "custom_id": "tt:redo", "label": "이 멤버로 다시 입장하기", "emoji": {"name": "🔁"}}
DROP = {"type": 2, "style": 4, "custom_id": "tt:drop", "label": "방 삭제", "emoji": {"name": "🗑️"}}
RENAME = {"type": 2, "style": 2, "custom_id": "tt:name", "label": "이름 바꾸기", "emoji": {"name": "✏️"}}
CLOSE = {"type": 2, "style": 2, "custom_id": "tt:close", "label": "닫기", "emoji": {"name": "📁"}}


def tt_panel(cfg=None):
    """버튼만 달린 짧은 안내 (비공개 대화 스레드용). 한 줄 5개 제한이라 [🗑️ 방 삭제]는 둘째 줄."""
    row = tt_buttons(rec=True)
    return {"content": "-# 🧵 이 대화용 버튼이에요.", "flags": SILENT,
            "components": [{"type": 1, "components": row}, {"type": 1, "components": [RENAME, CLOSE, DROP]}],
            "allowed_mentions": {"parse": []}}


def room_owner(tid):
    """비공개 대화를 만든 사람: 봇이 만든 방은 기록, 사람이 직접 만든 스레드는 디스코드 owner_id. 모르면 None."""
    by = (bot.load_state().get("group", {}).get("rooms") or {}).get(str(tid))
    if by:
        return str(by)
    try:
        th = bot.api("GET", f"/channels/{tid}") or {}
    except RuntimeError:
        return None
    owner = str(th.get("owner_id") or "") or None
    try:  # 기록 전에 봇이 만든 방: 처음 메시지 중 '<@id>님이 비공개 대화를 열었어요'로 찾음
        for m in bot.api("GET", f"/channels/{tid}/messages?after=0&limit=20") or []:
            got = re.match(r"<@!?(\d+)>님이 비공개 대화를 열었어요", m.get("content") or "")
            if got and str((m.get("author") or {}).get("id")) == owner:
                return got.group(1)
    except RuntimeError:
        pass
    return owner


def drop_check(cfg, tid, uid, roles, me=None):
    """[🗑️ 방 삭제]·[✏️ 이름 바꾸기]를 눌러도 되는지. 비공개 대화 채널 아래 스레드만, 만든 사람·운영진만. (가능 여부, 안 되면 안내)"""
    try:
        th = bot.api("GET", f"/channels/{tid}") or {}
    except RuntimeError as e:
        return False, f"방 정보를 읽지 못했어요: {str(e)[:80]}"
    parents = tt_conf(cfg)["parent_ids"] | {private_channel(cfg) or ""}
    if str(th.get("parent_id")) not in parents - {""} or th.get("type") not in (11, 12):
        return False, "비공개 대화 방에서만 지울 수 있어요."
    staff = bool(set(cfg.get("staff_role_ids") or []) & set(roles or []))
    p = _party_of(tid)
    if p:
        return False, "파티 스레드는 카드의 [내 기록 빼기]로 지워 주세요."
    owner = room_owner(tid)
    if owner == str(me):
        owner = None  # 예전에 봇이 만든 방(만든 사람 기록 없음)은 운영진만
    if not staff and str(uid) != owner:
        return False, ("이 방을 만든 사람이나 운영진만 지울 수 있어요." if owner
                       else "만든 사람 기록이 없는 방이라 운영진만 지울 수 있어요.")
    return True, ""


def rename_room(cfg, tid, uid, roles, name, me=None):
    """[✏️ 이름 바꾸기]: 만든 사람·운영진만. 앞의 🔒는 유지. 반환: 안내."""
    p = _party_of(tid)
    if p:  # 파티 스레드: 파티원·운영진 (시각을 고치면 이름이 다시 '레이드 시각 파티'로 바뀜)
        staff = bool(set(cfg.get("staff_role_ids") or []) & set(roles or []))
        if not (staff or in_party(p, uid)):
            return "이 파티원이나 운영진만 이름을 바꿀 수 있어요."
    else:
        ok, why = drop_check(cfg, tid, uid, roles, me)
        if not ok:
            return why.replace("지울 수", "바꿀 수")
    name = " ".join(str(name or "").split())
    if not name:
        return "새 이름을 적어 주세요."
    if not p and not name.startswith("🔒"):
        name = f"🔒 {name}"
    try:
        bot.thread_call(tid, "PATCH", f"/channels/{tid}", {"name": name[:100]}, wait429=False)  # 이름 변경 제한은 10분까지 걸려 기다리면 다른 버튼이 멈춤
    except RuntimeError as e:
        bot.log(f"비공개 대화 이름 바꾸기 실패 ({str(e)[:100]})")
        if " 429 " in str(e):
            return "이름은 10분에 두 번까지만 바꿀 수 있어요 (디스코드 제한). 잠시 뒤 다시 해 주세요."
        return "이름을 바꾸지 못했어요. 봇에 스레드 관리하기 권한이 있는지 확인해 주세요."
    return f"이름을 **{name[:100]}**(으)로 바꿨어요."


def thread_place_ok(cfg, tid):
    """비공개 대화방·파티 스레드(비공개 대화 채널·파티-공지 아래 스레드)인지. (스레드 정보, 안 되면 None)"""
    try:
        th = bot.api("GET", f"/channels/{tid}") or {}
    except RuntimeError:
        return None
    parents = tt_conf(cfg)["parent_ids"] | {private_channel(cfg) or "", str(cfg.get("group", {}).get("record_channel_id") or "")}
    if th.get("type") not in (11, 12):
        return None
    known = any(q.get("parent") and q.get("ch") == str(tid) for q in _st()[1]["parties"].values())  # 다른 채널에서 만든 파티 스레드
    return th if known or str(th.get("parent_id")) in parents - {""} else None


def close_room(cfg, tid, uid, roles, me=None, prompt_mid=None):
    """[📁 닫기]: 스레드를 접음(지우지 않음, 누가 글을 쓰면 다시 열림). 닫기는 되돌릴 수 있어서
    그 스레드 멤버(파티원·방 사람들)와 운영진이면 누구나. 반환: 안내."""
    if not thread_place_ok(cfg, tid):
        return "파티 스레드나 비공개 대화방에서만 닫을 수 있어요."
    staff = bool(set(cfg.get("staff_role_ids") or []) & set(roles or []))
    p = _party_of(tid)
    if not (staff or (p and in_party(p, uid)) or str(uid) in thread_member_ids(cfg, tid, me)):
        return "이 스레드 멤버나 운영진만 닫을 수 있어요."
    if prompt_mid:  # '닫을까요?' 글은 닫기 전에 지움 (닫힌 스레드엔 지우기가 막힘)
        try:
            bot.api("DELETE", f"/channels/{tid}/messages/{prompt_mid}")
        except RuntimeError:
            pass
    try:
        bot.api("PATCH", f"/channels/{tid}", {"archived": True})
        st = bot.load_state()  # 사람이 직접 닫았으니 분배 전이어도 봇이 다시 열지 않음
        st.setdefault("group", {}).setdefault("closed", {})[str(tid)] = now_ms()
        bot.save_state(st)
    except RuntimeError as e:
        bot.log(f"스레드 닫기 실패 ({str(e)[:100]})")
        return "스레드를 닫지 못했어요. 봇에 스레드 관리하기 권한이 있는지 확인해 주세요."
    return "스레드를 닫았어요. 다시 이야기하려면 목록에서 열어 글을 쓰면 돼요."


ASK_EVERY = 7 * DAY


def ask_keep(cfg, tid, now=None):
    """[계속 쓰기]: 이 스레드의 다음 질문은 7일 뒤로 (기록이 남아 있는 동안만 다시 물음)."""
    now = now or now_ms()
    st = bot.load_state()
    st.setdefault("group", {}).setdefault("ask", {})[str(tid)] = now + ASK_EVERY
    bot.save_state(st)


def close_prompts(cfg, st, r, now):
    """분배가 끝나고 hours(기본 24)시간이 지난 파티 스레드·대화방에 '닫을까요?'를 조용히 스레드당 1번 올림.
    config distribute.ask_close_hours (0=끔). 닫기는 사람이 누를 때만. 상태를 바꿨으면 True."""
    hours = float((cfg.get("distribute") or {}).get("ask_close_hours", 24))
    if not hours or bot.DRY:
        return False
    recs = (st.get("dist") or {}).get("threads") or {}
    asks = st.setdefault("group", {}).setdefault("ask", {})
    changed, sent = False, 0
    for pid, p in r["parties"].items():
        ch = str(p.get("ch") or "")
        rec = recs.get(str(p.get("post") or ""))
        if not (p.get("parent") and ch and rec and rec.get("complete") and rec.get("done_at")):
            continue
        if now - rec["done_at"] < hours * H or now < asks.get(ch, 0):
            continue  # 아직이거나, 이미 물었거나(스레드당 1번), 계속 쓰기로 미룸
        body = {"content": "📁 분배가 끝났어요. 이 스레드를 닫을까요? (닫아도 글을 쓰면 다시 열려요)", "flags": SILENT,
                "allowed_mentions": {"parse": []},
                "components": [{"type": 1, "components": [
                    {"type": 2, "style": 1, "custom_id": "tt:close", "label": "닫기", "emoji": {"name": "📁"}},
                    {"type": 2, "style": 2, "custom_id": "tt:keep", "label": "계속 쓰기"}]}]}
        if sent >= 5:
            break  # 처음 반영할 때 옛 기록이 한꺼번에 몰려도 한 번에 5개까지 (나머지는 다음 분에)
        try:
            th = bot.api("GET", f"/channels/{ch}")
            if th is None or (th.get("thread_metadata") or {}).get("archived"):
                asks[ch] = 10 ** 15  # 이미 닫혔거나 없는 스레드: 물을 필요 없음 (열어 두려면 다시 쓰면 됨)
            else:
                bot.api("POST", f"/channels/{ch}/messages", body)  # 닫힌 스레드를 다시 열지 않게 thread_call 안 씀
                asks[ch] = 10 ** 15  # 물었음 (계속 쓰기를 누르면 7일 뒤로 바뀜)
                sent += 1
        except RuntimeError as e:
            bot.log(f"닫기 질문 실패 ({str(e)[:80]})")
            asks[ch] = now + H  # 실패하면 1시간 뒤 다시
        bot.save_state(st)  # 물을 때마다 바로 저장: 뒤 단계에서 오류가 나도 같은 글이 반복되지 않게
        changed = True
    return changed


KEEP_CHECK = H  # 보관 여부는 스레드당 1시간에 한 번만 확인


def keep_open(cfg, st, r, now):
    """분배가 안 끝난 파티 스레드가 디코 자동 보관(7일 무활동)으로 사라지면 조용히 다시 엶.
    분배 완료·기록 삭제·사람이 직접 닫은 스레드는 건드리지 않음. config distribute.keep_open (기본 true).
    상태를 바꿨으면 True."""
    if bot.DRY or not (cfg.get("distribute") or {}).get("keep_open", True):
        return False
    recs = (st.get("dist") or {}).get("threads") or {}
    g = st.setdefault("group", {})
    seen, closed = g.setdefault("kept", {}), g.setdefault("closed", {})
    changed, n = False, 0
    for p in r["parties"].values():
        ch, rec = str(p.get("ch") or ""), recs.get(str(p.get("post") or ""))
        if not (p.get("parent") and ch and rec) or rec.get("complete") or rec.get("off"):
            continue
        if now - seen.get(ch, 0) < KEEP_CHECK or n >= 10:
            continue
        seen[ch] = now
        changed = True
        n += 1
        try:
            th = bot.api("GET", f"/channels/{ch}")
            if th is None:
                continue
            if not (th.get("thread_metadata") or {}).get("archived"):
                closed.pop(ch, None)  # 다시 열려 있음: 직접 닫은 표시 해제
            elif ch not in closed:
                bot.api("PATCH", f"/channels/{ch}", {"archived": False})
                bot.log(f"{ch}: 분배 전 자동 보관된 파티 스레드 다시 열기")
        except RuntimeError as e:
            bot.log(f"스레드 다시 열기 실패 ({str(e)[:80]})")
    return changed


QUIET_CHECK = H  # 조용한 스레드 정리는 1시간에 한 번만


def _name_at(name, now):
    """스레드 이름의 'M/D(요일) HH:MM'을 입장 ms로 (연도는 now 기준, 미래로 많이 벗어나면 작년). 없으면 None."""
    m = re.search(r"(\d{1,2})/(\d{1,2})\(.\) (\d{1,2}):(\d{2})", name)
    if not m:
        return None
    t = kst(now)
    try:
        at = int(t.replace(month=int(m[1]), day=int(m[2]), hour=int(m[3]), minute=int(m[4]),
                           second=0, microsecond=0).timestamp() * 1000)
    except ValueError:
        return None
    return at - 365 * DAY if at - now > 180 * DAY else at


def _is_talk(m):
    """스레드를 열어 둘 이유가 되는 메시지: 사람이 쓴 글, 봇의 🔔 재입장 알림. 카드·📣 줄·질문·시스템 메시지는 아님."""
    if (m.get("author") or {}).get("bot"):
        return (m.get("content") or "").startswith("🔔")
    return m.get("type", 0) in (0, 19)


def _week_prompt(days):
    return {"content": f"🗓️ 입장한 지 일주일이 지났어요. 같은 멤버로 다시 기록하거나 닫을 수 있어요. (조용하면 {days:g}일 뒤 닫혀요)",
            "flags": SILENT, "allowed_mentions": {"parse": []},
            "components": [{"type": 1, "components": [
                {"type": 2, "style": 3, "custom_id": "tt:again", "label": "이 멤버로 입장 기록", "emoji": {"name": "✅"}},
                {"type": 2, "style": 2, "custom_id": "tt:close", "label": "닫기", "emoji": {"name": "📁"}}]}]}


def quiet_archive(cfg, st, r, now):
    """입장 뒤 quiet_prompt_days(기본 7)일이 지난 파티 스레드에는 [이 멤버로 입장 기록]·[닫기]를 알림 없이 1번 올림.
    입장 시각과 마지막 대화가 모두 quiet_archive_days(기본 9 = 7일 유지 + 재입장 여유 2일, 0=끔)일 지난 파티 스레드를 메시지 없이 보관(목록에서 숨김).
    지우지 않으므로 글을 쓰면 다시 열림. 분배가 진행 중이거나 [계속 쓰기]로 미룬 스레드, 비공개 그룹방은 그대로 둠.
    입장 기록은 쿨타임 뒤 정리되므로 스레드·분배글 이름으로도 짝을 찾음. 상태를 바꿨으면 True."""
    limit = float((cfg.get("distribute") or {}).get("quiet_archive_days", 9)) * DAY
    g = st.setdefault("group", {})
    if bot.DRY or not limit or not cfg.get("guild_id") or now - g.get("quiet_at", 0) < QUIET_CHECK:
        return False
    g["quiet_at"] = now
    first = float((cfg.get("distribute") or {}).get("quiet_prompt_days", 7)) * DAY
    first = first if 0 < first < limit else limit  # 0이면 버튼 없이 보관만
    prompted, snaps = g.setdefault("prompted", {}), g.get("snap") or {}
    ask = []
    party_of = {str(p.get("ch")): p for p in r["parties"].values()}
    asks = g.get("ask") or {}
    try:
        me = str(bot.api("GET", "/users/@me")["id"])
        rows = (bot.api("GET", f"/guilds/{cfg['guild_id']}/threads/active") or {}).get("threads") or []
        old = []
        for t in rows:
            tid, name = str(t["id"]), str(t.get("name") or "")
            if not name.endswith(" 파티") or str(t.get("owner_id")) != me:
                continue
            p = party_of.get(tid) or snaps.get(tid)
            if (p or {}).get("room"):
                continue
            at = p["at"] if p else _name_at(name, now)
            if at is not None:
                at = max(at, bot.snow_ms(tid))  # 지난 시각으로 뒤늦게 기록한 스레드도 만든 뒤부터 셈
            if at is None or now - at < first or now < asks.get(tid, 0) < 10 ** 15:
                continue  # 날짜를 모르거나, 최근·예정 파티거나, 계속 쓰기로 미룸
            if tid in prompted:
                if now - at >= limit and now - prompted[tid] >= limit - first:  # 버튼을 올리고도 이틀은 기다림
                    old.append((tid, name, p))
            elif now - at >= limit:
                old.append((tid, name, p))
            elif p or _raid_of(cfg, name):  # 레이드를 알 수 있어야 다시 기록할 수 있음
                ask.append(tid)
        for tid in ask[:5]:  # 한 번에 5개까지 (나머지는 다음 시간에)
            prompted[tid] = now  # 실패해도 다시 안 물음 (한 스레드가 나머지를 막지 않게)
            try:
                bot.api("POST", f"/channels/{tid}/messages", _week_prompt((limit - first) / DAY))
            except RuntimeError as e:
                bot.log(f"일주일 버튼 올리기 실패 ({str(e)[:80]})")
            bot.save_state(st)  # 바로 저장: 뒤 단계에서 오류가 나도 같은 글이 반복되지 않게
        for tid in list(prompted)[:-200]:
            prompted.pop(tid)
        if not old:
            return True
        busy = {d for d, rec in ((st.get("dist") or {}).get("threads") or {}).items()
                if not rec.get("complete") and not rec.get("off")}
        # 분배글 제목은 '레이드 날짜 분배', 파티 스레드는 '레이드 날짜 파티'
        busy_names = {str((bot.api("GET", f"/channels/{d}") or {}).get("name") or "").removesuffix(" 분배") for d in busy}
    except RuntimeError as e:
        bot.log(f"조용한 스레드 정리: 조회 실패, 다음에 다시 ({str(e)[:80]})")
        return True
    for tid, name, p in old:
        if str((p or {}).get("post") or "") in busy or name.removesuffix(" 파티") in busy_names:
            continue  # 분배 진행 중
        try:
            msgs = bot.api("GET", f"/channels/{tid}/messages?limit=50") or []
            if any(_is_talk(m) and now - bot.snow_ms(m["id"]) < limit for m in msgs):
                continue
            bot.api("PATCH", f"/channels/{tid}", {"archived": True})
            bot.log(f"{tid}: 조용한 파티 스레드 보관")
        except RuntimeError as e:
            bot.log(f"조용한 스레드 보관 실패 ({str(e)[:80]})")
    return True


def drop_room(cfg, tid, uid, roles, me=None):
    """비공개 대화 방 삭제 (다시 확인 후). 연결 기록(만든 사람·소그룹 글 연결)도 정리. 반환: 안내 (성공이면 방이 사라져 안 보일 수 있음)."""
    ok, why = drop_check(cfg, tid, uid, roles, me)
    if not ok:
        return why
    try:
        bot.api("DELETE", f"/channels/{tid}")
    except RuntimeError as e:
        bot.log(f"비공개 대화 삭제 실패 ({str(e)[:100]})")
        return "방을 지우지 못했어요. 봇에 스레드 관리하기 권한이 있는지 확인해 주세요."
    st = bot.load_state()
    g = st.setdefault("group", {})
    (g.get("rooms") or {}).pop(str(tid), None)
    for src, t in list((g.get("private") or {}).items()):
        if str(t) == str(tid):
            g["private"].pop(src)
    bot.save_state(st)
    bot.log(f"비공개 대화 삭제: {tid}")
    return "방을 지웠어요."


def tt_refresh_panels(cfg, me):
    """반영 때 1번: 비공개 대화 채널의 열린 스레드에 고정된 봇 버튼 메시지를 지금 버튼 줄로 맞춤
    (버튼이 추가·삭제돼도 기존 스레드가 같은 버튼 줄을 갖게). 바꾼 개수."""
    parents = tt_conf(cfg)["parent_ids"]
    if bot.DRY or not parents or not cfg.get("guild_id"):
        return 0
    try:
        rows = (bot.api("GET", f"/guilds/{cfg['guild_id']}/threads/active") or {}).get("threads") or []
    except RuntimeError as e:
        bot.log(f"열린 스레드 목록 실패 ({str(e)[:80]})")
        return 0
    want = tt_panel(cfg)["components"]
    ids_want = [c["custom_id"] for r in want for c in r["components"]]
    n = 0
    for t in rows:
        if str(t.get("parent_id")) not in parents:
            continue
        try:
            pins = bot.api("GET", f"/channels/{t['id']}/pins") or []
        except RuntimeError:
            continue
        if isinstance(pins, dict):
            pins = [x.get("message", x) for x in pins.get("items") or []]
        for m in pins:
            comps = [c.get("custom_id") for r in m.get("components") or [] for c in r.get("components") or []]
            if str((m.get("author") or {}).get("id")) != str(me) or "tt:tag" not in comps or comps == ids_want:
                continue
            try:
                bot.api("PATCH", f"/channels/{t['id']}/messages/{m['id']}", {"components": want})
                n += 1
            except RuntimeError as e:
                bot.log(f"버튼 갱신 실패 ({str(e)[:80]})")
    if n:
        bot.log(f"비공개 대화 버튼 갱신: {n}개")
    return n


def tt_post_panel(cfg, tid, body=None):
    """버튼 메시지를 알림 없이 올리고 고정함(대화가 몰려도 위에 남도록). 고정 안내 시스템 메시지는 지움.
    고정 실패는 버튼 게시에 영향 없음."""
    try:
        msg = bot.thread_call(tid, "POST", f"/channels/{tid}/messages", body or tt_panel(cfg))
    except RuntimeError as e:
        bot.log(f"스레드 버튼 달기 실패 ({str(e)[:100]})")
        return False
    mid = (msg or {}).get("id")
    if mid:
        try:
            bot.thread_call(tid, "PUT", f"/channels/{tid}/pins/{mid}")
        except RuntimeError as e:
            bot.log(f"스레드 버튼 고정 실패 — 봇에 메시지 고정/관리 권한 필요 ({str(e)[:100]})")
        else:
            drop_pin_notice(tid, mid)
    return True


def _party_of(tid):
    _, r = _st()
    for p in r["parties"].values():
        if p.get("parent") and p.get("ch") == str(tid) and not p.get("room"):  # 대화방은 파티 스레드가 아님
            return p
    return None


def thread_member_ids(cfg, tid, me=None):
    """스레드 멤버 ID 목록. 디스코드 스레드 멤버 목록을 먼저 읽고, 못 읽으면(서버 멤버 인텐트 꺼짐 등)
    파티 스레드는 입장 기록의 파티원, 그 밖은 첫 글 태그·글쓴이·댓글 단 사람으로 대신함. 봇 자신은 뺌."""
    ids = None
    try:
        rows = bot.api("GET", f"/channels/{tid}/thread-members")
        if rows is not None:
            ids = [str(m.get("user_id") or m.get("id")) for m in rows]
    except RuntimeError as e:
        bot.log(f"스레드 멤버 목록 읽기 실패 → 대신 추정 ({str(e)[:80]})")
    if ids is None:
        p = _party_of(tid)
        ids = list(p["members"]) if p and p["members"] != "all" else group_members(cfg, tid, limit=TAG_MAX * 2)
    out = []
    for u in ids:
        if u and u != str(me) and u not in out:
            out.append(u)
    return out


def tt_allowed(cfg, uid, members):
    return tt_conf(cfg)["who"] == "anyone" or str(uid) in members


def tag_bodies(uid, ids):
    """멤버 전체 태그 메시지. 누른 사람은 빼고, 허용 멘션은 이 사람들뿐."""
    ids = [u for u in ids if u != str(uid)][:TAG_MAX]
    if not ids:
        return []
    out, cur = [], []
    for u in ids:  # 2000자 제한: 25명씩 끊어서
        cur.append(u)
        if len(cur) == 25:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    bodies = []
    for i, chunk in enumerate(out):
        head = f"📣 <@{uid}>님이 이 스레드 멤버를 불렀어요\n" if i == 0 else ""
        bodies.append({"content": head + " ".join(f"<@{u}>" for u in chunk),
                       "allowed_mentions": {"parse": [], "users": chunk}})
    return bodies


def tag_all(cfg, tid, uid, me=None):
    """[📣 멤버 전체 태그]. 반환: 누른 사람에게만 보일 안내."""
    members = thread_member_ids(cfg, tid, me)
    if not tt_allowed(cfg, uid, members):
        return "이 스레드 멤버만 누를 수 있어요."
    bodies = tag_bodies(uid, members)
    if not bodies:
        return "부를 다른 멤버가 없어요."
    for b in bodies:
        bot.thread_call(tid, "POST", f"/channels/{tid}/messages", b)
    n = sum(len(b["allowed_mentions"]["users"]) for b in bodies)
    bot.log(f"스레드 멤버 태그: {n}명")
    return f"{n}명을 불렀어요."


def tt_add_members(cfg, tid, uid, ids, me=None):
    """[➕ 멤버 추가]에서 고른 사람을 스레드에 넣음. 파티 스레드는 입장 기록에도 넣어야 해서 카드의 [인원 추가]로 안내."""
    members = thread_member_ids(cfg, tid, me)
    if not tt_allowed(cfg, uid, members):
        return "이 스레드 멤버만 사람을 추가할 수 있어요."
    if _party_of(tid):
        return "파티 스레드는 카드의 **➕ 인원 추가**로 넣어 주세요. 입장 기록에도 같이 들어가요."
    new = [u for u in dict.fromkeys(str(i) for i in ids) if u not in members]
    if not new:
        return "추가할 새 사람이 없어요. 이미 멤버이거나 고르지 않았어요."
    ok, bad = [], []
    for u in new:
        try:
            bot.thread_call(tid, "PUT", f"/channels/{tid}/thread-members/{u}")
            ok.append(u)
        except RuntimeError as e:
            bot.log(f"스레드 멤버 추가 실패 ({str(e)[:80]})")
            bad.append(u)
    lines = []
    if ok:
        lines.append("추가했어요: " + " ".join(f"<@{u}>" for u in ok))
    if bad:
        lines.append("못 넣었어요 (봇 권한 부족 등): " + " ".join(f"<@{u}>" for u in bad))
    return "\n".join(lines)


def party_member_ids(tid):
    """파티 스레드의 입장 기록 파티원 (아니면 None). 이름 입력창이 기록 기준으로 사람을 찾게."""
    p = _party_of(tid)
    return None if not p or p["members"] == "all" else list(p["members"])


def party_remove(cfg, tid, uid, roles, ids):
    """파티 카드 [➖ 인원 빼기]: 고른 사람을 입장 기록(카드·쿨타임·알림)과 파티 스레드에서 같이 뺌.
    누를 수 있는 사람은 [➕ 인원 추가]와 같음(기록한 사람·파티원·운영진). 기록은 마지막 한 명이 남아야 해서
    (전부 빼려면 [내 기록 빼기]) 남는 사람이 없으면 거절."""
    st, r = _st()
    pid = next((k for k, q in r["parties"].items()
                if q.get("parent") and not q.get("room") and q.get("ch") == str(tid)), None)
    live = r["parties"].get(pid) if pid else None
    if live is None:
        return "이미 없는 기록이에요."
    if live["members"] == "all":
        return "길드 전체 기록에서는 사람을 뺄 수 없어요."
    if not can_edit(cfg, live, str(uid), roles):
        return "기록한 사람·파티원·운영진만 뺄 수 있어요."
    want = list(dict.fromkeys(str(i) for i in ids))
    out = [u for u in want if u in live["members"]]
    skipped = [u for u in want if u not in live["members"]]
    if not out:
        return "뺄 사람이 없어요. 이 파티원이 아니거나 고르지 않았어요."
    if len(out) >= len(live["members"]):
        return "파티원을 모두 뺄 수는 없어요. 기록을 지우려면 카드의 **내 기록 빼기**를 써 주세요."
    for u in out:
        live["members"].remove(u)
        live.setdefault("out", []).append(u)  # 카드에 '빠짐'으로 표시
        if u in live.get("subs", []):
            live["subs"].remove(u)
    if live.get("by") in out:
        live["by"] = live["members"][0]  # 빠진 사람이 기록자로 남아 수정 권한을 갖지 않게
    bot.save_state(st)
    gone = []
    if not bot.DRY:
        for u in out:
            try:
                bot.thread_call(tid, "DELETE", f"/channels/{tid}/thread-members/{u}")
            except RuntimeError as e:
                bot.log(f"파티 스레드 멤버 제외 실패 ({str(e)[:80]})")
                gone.append(u)
    _edit_card(cfg, pid, live)
    refresh_board(cfg)
    note = "뺐어요: " + " ".join(f"<@{u}>" for u in out)
    if gone:
        note += "\n기록에선 뺐지만 스레드에서는 못 뺐어요: " + " ".join(f"<@{u}>" for u in gone)
    if skipped:
        note += "\n파티원이 아니라 건너뛰었어요: " + " ".join(f"<@{u}>" for u in skipped)
    return note


def tt_remove_members(cfg, tid, uid, ids, me=None, roles=None):
    """[➖ 멤버 제외]: 고른 사람을 스레드에서 뺌 (중간에 빠진 사람·탈퇴한 길드원 정리). 봇 자신은 못 뺌.
    파티 스레드는 입장 기록에서도 같이 뺌(party_remove)."""
    if _party_of(tid):
        return party_remove(cfg, tid, uid, roles, ids)
    members = thread_member_ids(cfg, tid, me)
    if not tt_allowed(cfg, uid, members):
        return "이 스레드 멤버만 사람을 뺄 수 있어요."
    out = [u for u in dict.fromkeys(str(i) for i in ids) if u in members]
    if not out:
        return "뺄 사람이 없어요. 이 스레드 멤버가 아니거나 고르지 않았어요."
    ok, bad = [], []
    for u in out:
        try:
            bot.thread_call(tid, "DELETE", f"/channels/{tid}/thread-members/{u}")
            ok.append(u)
        except RuntimeError as e:
            bot.log(f"스레드 멤버 제외 실패 ({str(e)[:80]})")
            bad.append(u)
    lines = []
    if ok:
        lines.append("뺐어요: " + " ".join(f"<@{u}>" for u in ok))
    if bad:
        lines.append("못 뺐어요 (봇 권한 부족 등): " + " ".join(f"<@{u}>" for u in bad))
    return "\n".join(lines)


# ---------- 📣 버튼 아래로 다시 올리기 ----------
# 디스코드 봇은 채널 목록·사이드바에 버튼을 넣을 수 없어서, 파티 스레드·비공개 대화에서 사람 메시지가
# 쌓이면(기본 5개) 조용해진 뒤 [📣 멤버 전체 태그] 한 줄을 맨 아래에 다시 올리고 이전 것은 지움.
# 알림 없음(@silent, 멘션 없음), 스레드마다 항상 1개만.

STICKY_ID = "tt:tag:s"


def sticky_after(cfg):
    """사람 메시지 몇 개가 쌓이면 다시 올릴지. 0이면 끔 (config thread_tools.sticky_after, 기본 5)."""
    try:
        return max(0, int((cfg.get("thread_tools") or {}).get("sticky_after", 5)))
    except (TypeError, ValueError):
        return 5


def sticky_parents(cfg):
    g = cfg.get("group", {})
    return (tt_conf(cfg)["parent_ids"] | {private_channel(cfg) or "", str(g.get("record_channel_id") or "")}) - {""}


def sticky_body():
    return {"content": "", "flags": SILENT, "allowed_mentions": {"parse": []},
            "components": [{"type": 1, "components": [
                {"type": 2, "style": 2, "custom_id": STICKY_ID, "label": "멤버 전체 태그", "emoji": {"name": "📣"}}]}]}


def _is_sticky(m, me):
    return (str((m.get("author") or {}).get("id")) == str(me)
            and any(c.get("custom_id") == STICKY_ID for r in m.get("components") or [] for c in r.get("components") or []))


def sticky_repost(cfg, tid, me):
    """맨 아래에 📣 한 줄을 올리고 최근 메시지 중 예전 📣 줄은 지움. 이미 맨 아래면 그대로. 반환: 새로 올렸는지."""
    if bot.DRY:
        return False
    try:
        msgs = bot.api("GET", f"/channels/{tid}/messages?limit=50") or []
    except RuntimeError as e:
        bot.log(f"📣 다시 올리기: 메시지 읽기 실패 ({str(e)[:80]})")
        return False
    if msgs and _is_sticky(msgs[0], me):  # 최신순: 이미 맨 아래
        return False
    try:
        bot.thread_call(tid, "POST", f"/channels/{tid}/messages", sticky_body())
    except RuntimeError as e:
        bot.log(f"📣 다시 올리기 실패 ({str(e)[:80]})")
        return False
    for m in msgs:
        if _is_sticky(m, me):
            try:
                bot.api("DELETE", f"/channels/{tid}/messages/{m['id']}")
            except RuntimeError as e:
                bot.log(f"예전 📣 줄 삭제 실패 ({str(e)[:80]})")
    return True


def sticky_all(cfg, me):
    """켜질 때 1번: 열린 파티 스레드·비공개 대화 맨 아래에 📣 줄을 올림 (이미 맨 아래면 그대로, 알림 없음). 올린 개수."""
    if bot.DRY or not sticky_after(cfg) or not cfg.get("guild_id"):
        return 0
    try:
        rows = (bot.api("GET", f"/guilds/{cfg['guild_id']}/threads/active") or {}).get("threads") or []
    except RuntimeError as e:
        bot.log(f"열린 스레드 목록 실패 ({str(e)[:80]})")
        return 0
    parents = sticky_parents(cfg)
    n = sum(1 for t in rows if str(t.get("parent_id")) in parents and sticky_repost(cfg, str(t["id"]), me))
    if n:
        bot.log(f"📣 줄 올림: {n}개 스레드")
    return n
