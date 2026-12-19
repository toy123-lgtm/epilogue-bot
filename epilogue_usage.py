"""명령어·버튼 사용 기록 (토이 전용 조회).

모든 슬래시 명령과 버튼 클릭을 '누가·언제·무엇을' 기록한다. 분배표 지급 체크 버튼은 '누가 누구 몫을' 눌렀는지도 남김.
기록은 상태 파일 옆 usage_log.json 에 따로 저장 (기록 파일과 잠금이 겹치지 않게). 60일 지나면 삭제.
조회: /사용기록 (config owner_user_ids 에 있는 사람만).
"""
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
DAY = 86400 * 1000
KEEP_DAYS = 60
MAX_EVENTS = 20000
_LOCK = threading.Lock()

# 키 → 이름. 여기에 없는 키는 '미사용 후보' 목록에 안 나옴 (새 기능을 넣으면 여기에도 추가)
COMMANDS = {
    "cmd:미지급": "/미지급", "cmd:쿨타임": "/쿨타임", "cmd:달력": "/달력", "cmd:추첨": "/추첨", "cmd:기타분배": "/기타분배",
    "cmd:대나무숲": "/대나무숲", "cmd:통계": "/통계", "cmd:사용기록": "/사용기록", "cmd:입장버튼": "/입장버튼",
    "cmd:일정표": "/일정표", "cmd:대숲패널": "/대숲패널", "cmd:대숲잠금": "/대숲잠금", "cmd:대숲확인": "/대숲확인",
    "cmd:대숲숨김": "/대숲숨김", "cmd:대숲차단": "/대숲차단",
}
BUTTONS = {
    "raid:pick": "입장 기록 버튼판의 레이드 버튼", "raid:who": "입장 기록: 같이 간 사람 선택", "raid:solo": "입장 기록: 혼자",
    "raid:voice": "입장 기록: 🔊 음성채널 불러오기", "raid:again": "같은 파티로 입장 기록",
    "raid:sub": "🔔 알림 받기", "raid:unsub": "🔕 그만 받기", "raid:time": "🕘 시각 수정", "raid:del": "내 기록 빼기",
    "raid:post": "파티 카드 분배글 만들기·고치기", "raid:draw": "🎲 아이템 추첨", "raid:add": "➕ 파티 인원 추가",
    "raid:addwho": "인원 추가: 사람 선택", "raid:addname": "인원 추가: 이름으로", "raid:week": "📅 이번 주 내 일정",
    "raid:cal": "📆 이번 달 달력", "grp:rec": "소그룹: 이 멤버로 입장 기록", "grp:xd": "소그룹: 이 멤버로 기타 분배글",
    "gp:go": "소그룹: 입장 기록 확정", "gp:xd": "소그룹: 기타 분배글 확정", "tt:tag": "📣 멤버 전체 태그",
    "tt:add": "➕ 멤버 추가", "tt:del": "➖ 멤버 제외", "tt:dist": "🧮 분배표 만들기", "xdist:who": "기타분배: 사람 선택",
    "xdist:edit": "기타분배: 내용 고치기", "dist": "분배표 지급 체크 버튼", "cf:write": "대숲 익명 글쓰기",
    "cf:reply": "대숲 답글", "cf:rep": "대숲 신고", "cf:del": "대숲 숨김 버튼", "cf:ok": "대숲 검수 승인", "cf:no": "대숲 검수 거절",
}
LABEL = {**COMMANDS, **BUTTONS}


def key_of(custom_id):
    """custom_id → 집계 키. 'raid:pick:zakum' → 'raid:pick', 'dist:3' → 'dist'."""
    p = (custom_id or "").split(":")
    if p[0] == "dist":
        return "dist"
    return ":".join(p[:2]) if len(p) > 1 else p[0]


def _path():
    import epilogue_bot as bot
    return os.path.join(os.path.dirname(os.path.abspath(bot.STATE_PATH)), "usage_log.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {"since": None, "ev": []}


def add(kind_key, uid, detail=None, now=None, lag=None):
    """기록 1건 추가. 실패해도 본 기능에 영향 없게 예외를 삼킴."""
    try:
        import epilogue_bot as bot
        if bot.DRY:
            return
        now = now or int(time.time() * 1000)
        with _LOCK:
            d = _load()
            d["since"] = d.get("since") or now
            e = {"t": now, "u": str(uid), "k": kind_key}
            if detail:
                e["d"] = detail
            if lag is not None:
                e["ms"] = lag
            d["ev"].append(e)
            cut = now - KEEP_DAYS * DAY
            d["ev"] = [x for x in d["ev"] if x["t"] >= cut][-MAX_EVENTS:]
            tmp = _path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            os.replace(tmp, _path())
    except Exception:
        import logging
        logging.exception("사용 기록 저장 실패")


def owner_ids(cfg):
    ids = cfg.get("owner_user_ids") or (cfg.get("confess") or {}).get("lookup_user_ids") or []
    return set(map(str, ids))


def is_owner(cfg, uid):
    return str(uid) in owner_ids(cfg)


def _when(ms):
    return datetime.fromtimestamp(ms / 1000, KST).strftime("%m/%d %H:%M")


def report(cfg, mode="요약", days=14, now=None):
    now = now or int(time.time() * 1000)
    d = _load()
    since = d.get("since")
    ev = [e for e in d["ev"] if e["t"] >= now - days * DAY]
    if not since:
        return "아직 사용 기록이 없어요. 이 기능이 켜진 뒤부터 쌓여요."
    head = f"🔎 **사용 기록 · 최근 {days}일** (기록 시작 {_when(since)}, 토이만 보임)"
    if mode == "분배표":
        rows = [e for e in ev if e["k"] == "dist"]
        lines = [head, f"**분배표 지급 체크 버튼** {len(rows)}회"]
        for e in reversed(rows[-25:]):
            dd = e.get("d") or ""
            lines.append(f"{_when(e['t'])} <@{e['u']}> → {dd}")
        if not rows:
            lines.append("기록 없음")
        return "\n".join(lines)[:1900]
    if mode == "사람별":
        per = {}
        for e in ev:
            x = per.setdefault(e["u"], {"n": 0, "last": 0, "k": {}})
            x["n"] += 1
            x["last"] = max(x["last"], e["t"])
            x["k"][e["k"]] = x["k"].get(e["k"], 0) + 1
        lines = [head]
        for u, x in sorted(per.items(), key=lambda kv: -kv[1]["n"])[:20]:
            top = ", ".join(f"{LABEL.get(k, k)} {v}" for k, v in sorted(x["k"].items(), key=lambda kv: -kv[1])[:3])
            lines.append(f"<@{u}> {x['n']}회 · {top} · 마지막 {_when(x['last'])}")
        if len(lines) == 1:
            lines.append("기록 없음")
        return "\n".join(lines)[:1900]
    # 요약: 기능별 횟수·사용자 수, 그리고 안 쓰인 것
    agg = {}
    for e in ev:
        a = agg.setdefault(e["k"], {"n": 0, "u": set(), "last": 0})
        a["n"] += 1
        a["u"].add(e["u"])
        a["last"] = max(a["last"], e["t"])

    def block(title, cat):
        used = sorted(((k, agg[k]) for k in cat if k in agg), key=lambda kv: -kv[1]["n"])
        out = [f"**{title}**"]
        out += [f"{cat[k]} — {a['n']}회·{len(a['u'])}명 (마지막 {_when(a['last'])})" for k, a in used] or ["(없음)"]
        return out
    unused = [LABEL[k] for k in LABEL if k not in agg]
    lines = [head] + block("명령어", COMMANDS) + block("버튼", BUTTONS)
    lags = sorted(e["ms"] for e in ev if "ms" in e)
    if lags:
        lines.append(f"**봇이 누름을 받기까지(디스코드→봇)** 중간 {lags[len(lags)//2]}ms · 90% {lags[int(len(lags)*0.9)]}ms · 최대 {lags[-1]}ms ({len(lags)}건)")
    lines.append(f"**안 쓰인 것 {len(unused)}개**: " + (", ".join(unused) or "없음"))
    days_logged = (now - since) / DAY
    if days_logged < days:
        lines.append(f"-# 기록이 {days_logged:.1f}일치뿐이라 '안 쓰인 것'은 참고만 하세요. 2주 이상 쌓인 뒤 판단 권장.")
    lines.append("-# `/사용기록 보기:사람별` 누가 썼는지 · `보기:분배표` 분배표 버튼을 누가 누구 몫으로 눌렀는지")
    return "\n".join(lines)[:1900]
