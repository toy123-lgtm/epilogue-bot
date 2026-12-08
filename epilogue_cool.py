"""레이드 입장 쿨타임 알림 (상시 봇 전용)

메이플랜드 레이드는 '처음 입장한 시각 + 7일' 뒤에 다시 들어갈 수 있어서 사람마다 요일·시간이 계속 밀림.
→ 입장할 때 버튼(또는 /입장)으로 기록하면, 다시 입장 가능해지는 시각에 그 사람에게 DM으로 알림.
  DM이 막혀 있으면 일정-신청 채널에서 그 사람만 멘션.
  알림의 [방금 입장함] 버튼을 누르면 다음 주 알림이 바로 예약돼서 매주 이어짐.

기록: state["cool"]["users"][유저ID][레이드키] = {"at": 입장 ms, "sent": 알림 보냄, "snooze": 다시 알림 ms}
"""
import re
import time
from datetime import datetime, timedelta, timezone

import epilogue_bot as bot

KST = timezone(timedelta(hours=9))
DEFAULT_RAIDS = [
    {"key": "zakum", "name": "자쿰", "emoji": "🔥"},
    {"key": "cwk", "name": "크림슨우드", "emoji": "🏰"},
    {"key": "toad", "name": "두꺼비", "emoji": "🐸"},
    {"key": "malay", "name": "말레이시아", "emoji": "🌴"},
    {"key": "horntail", "name": "혼테일", "emoji": "🐉"},
]
H = 3600 * 1000


def conf(cfg):
    c = cfg.get("cooldown", {})
    raids = c.get("raids") or DEFAULT_RAIDS
    return c, {r["key"]: r for r in raids}


def hours(cfg, key):
    c, raids = conf(cfg)
    return float(raids.get(key, {}).get("hours", c.get("hours", 168)))


def label(cfg, key):
    r = conf(cfg)[1].get(key, {"name": key, "emoji": ""})
    return f"{r['emoji']} {r['name']}".strip()


def when(ms):
    t = datetime.fromtimestamp(ms / 1000, KST)
    wd = "월화수목금토일"[t.weekday()]
    return f"{t.month}/{t.day}({wd}) {t.hour:02d}:{t.minute:02d}"


def parse_at(text, now_ms=None):
    """입장 시각 입력 해석 (한국 시간). 비우면 지금.
    예) 21:30 (오늘, 아직 안 지났으면 어제) / 어제 21:30 / 12/8 21:30 / 30분전 / 2시간전
    알아볼 수 없거나 미래·8일 넘게 지난 시각이면 None."""
    now_ms = now_ms or int(time.time() * 1000)
    now = datetime.fromtimestamp(now_ms / 1000, KST)
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s or s in ("지금", "방금"):
        return now_ms
    m = re.fullmatch(r"(\d+) ?(분|시간) ?전", s)
    if m:
        n = int(m[1]) * (60000 if m[2] == "분" else H)
        t = now_ms - n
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
                d = now.replace(month=int(m[2]), day=int(m[3]), hour=hh, minute=mm, second=0, microsecond=0)
            except ValueError:
                return None
            if d > now + timedelta(minutes=5):
                d = d.replace(year=d.year - 1)
        else:
            d = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            back = {"어제": 1, "그제": 2}.get(m[1] or "", 0)
            d -= timedelta(days=back)
            if not back and d > now + timedelta(minutes=5):
                d -= timedelta(days=1)  # "21:30"인데 아직 21:30 전이면 어제
        t = int(d.timestamp() * 1000)
    if t > now_ms + 5 * 60000 or now_ms - t > 8 * 24 * H:
        return None
    return t


def _users(st):
    return st.setdefault("cool", {}).setdefault("users", {})


def record(cfg, uid, key, at_text=None, now_ms=None):
    """입장 기록. 누른 사람에게만 보일 안내 문구 반환."""
    if key not in conf(cfg)[1]:
        return "모르는 레이드예요."
    now_ms = now_ms or int(time.time() * 1000)
    at = parse_at(at_text, now_ms)
    if at is None:
        return ("시각을 못 알아봤어요. 예: `21:30`, `어제 21:30`, `12/8 21:30`, `30분전` "
                "(지난 8일 안의 시각만 돼요)")
    st = bot.load_state()
    _users(st).setdefault(str(uid), {})[key] = {"at": at, "sent": False}
    bot.save_state(st)
    nxt = at + int(hours(cfg, key) * H)
    bot.log(f"쿨타임 기록: {key}")
    return (f"{label(cfg, key)} 입장 기록: **{when(at)}**\n"
            f"다음 입장 가능: **{when(nxt)}** — 그때 DM으로 알려 드릴게요.\n"
            "-# 시각이 다르면 `/입장`으로 다시 넣으면 덮어써요. 취소: `/입장취소`")


def cancel(cfg, uid, key):
    st = bot.load_state()
    mine = _users(st).get(str(uid), {})
    if mine.pop(key, None) is None:
        return f"{label(cfg, key)} 기록이 없어요."
    if not mine:
        _users(st).pop(str(uid), None)
    bot.save_state(st)
    return f"{label(cfg, key)} 기록과 알림을 지웠어요."


def snooze(cfg, uid, key, minutes=60, now_ms=None):
    now_ms = now_ms or int(time.time() * 1000)
    st = bot.load_state()
    e = _users(st).get(str(uid), {}).get(key)
    if not e:
        return "기록이 없어요. 입장하면 버튼을 눌러 주세요."
    e["snooze"] = now_ms + minutes * 60000
    e["sent"] = False
    bot.save_state(st)
    return f"{label(cfg, key)} {minutes}분 뒤({when(e['snooze'])})에 다시 알려 드릴게요."


def listing(cfg, uid, now_ms=None):
    now_ms = now_ms or int(time.time() * 1000)
    mine = _users(bot.load_state()).get(str(uid), {})
    _, raids = conf(cfg)
    lines = []
    for key in raids:
        e = mine.get(key)
        if not e:
            continue
        nxt = e["at"] + int(hours(cfg, key) * H)
        state = "🟢 지금 입장 가능" if nxt <= now_ms else f"⏳ {left(nxt - now_ms)} 남음"
        lines.append(f"{label(cfg, key)}: {when(nxt)}부터 · {state}  (지난 입장 {when(e['at'])})")
    if not lines:
        return "기록된 입장이 없어요. 레이드 들어갈 때 입장 버튼이나 `/입장`으로 기록해 주세요."
    return "🗓️ **내 레이드 다음 입장 가능 시각**\n" + "\n".join(lines)


def left(ms):
    m = int(ms // 60000)
    d, m = divmod(m, 1440)
    h, m = divmod(m, 60)
    return (f"{d}일 " if d else "") + (f"{h}시간 " if h else "") + (f"{m}분" if not d else "")


def raid_buttons(cfg, keys=None, with_list=False):
    _, raids = conf(cfg)
    btns = [{"type": 2, "style": 1, "custom_id": f"cool:in:{k}",
             "label": f"{r['name']} 입장", "emoji": {"name": r["emoji"]}}
            for k, r in raids.items() if keys is None or k in keys]
    if with_list:
        btns.append({"type": 2, "style": 2, "custom_id": "cool:list", "label": "내 쿨타임"})
    return [{"type": 1, "components": btns[i:i + 5]} for i in range(0, len(btns), 5)]


def panel(cfg):
    h = conf(cfg)[0].get("hours", 168)
    return {"content": "🗓️ **레이드 입장 기록**\n"
                       f"레이드에 **입장한 직후** 그 레이드 버튼을 눌러 주세요. {h / 24:g}일 뒤 다시 들어갈 수 있을 때 "
                       "**DM으로 알려 드려요.**\n"
                       "-# 늦게 눌렀으면 `/입장`에서 시각을 직접 넣을 수 있어요 (예: 어제 21:30). "
                       "내 일정 보기: `/쿨타임` · 기록은 나에게만 보여요.",
            "components": raid_buttons(cfg, with_list=True), "allowed_mentions": {"parse": []}}


def _dm(uid, body):
    ch = bot.api("POST", "/users/@me/channels", {"recipient_id": str(uid)})
    return bot.api("POST", f"/channels/{ch['id']}/messages", body)


def due(cfg, now_ms=None):
    """다시 입장 가능해진 기록에 알림 발송 (상시 봇이 1분마다 호출)."""
    if not conf(cfg)[0].get("enabled", True):
        return 0
    now_ms = now_ms or int(time.time() * 1000)
    st = bot.load_state()
    users = _users(st)
    sent = 0
    changed = False
    fallback = None
    for uid, mine in list(users.items()):
        for key, e in list(mine.items()):
            nxt = e["at"] + int(hours(cfg, key) * H)
            if now_ms - nxt > 30 * 24 * H:  # 한 달 넘게 안 간 기록은 정리
                mine.pop(key)
                changed = True
                continue
            at = e.get("snooze") or nxt
            if e.get("sent") or at > now_ms:
                continue
            if now_ms - at > 12 * H:  # 봇이 오래 꺼져 있었으면 뒤늦은 알림은 생략
                e["sent"] = True
                changed = True
                continue
            text = (f"🔔 **{label(cfg, key)}** 다시 입장할 수 있어요! (지난 입장 {when(e['at'])})\n"
                    "입장하면 아래 **방금 입장함**을 눌러 주세요. 다음 주 알림이 예약돼요.")
            comps = [{"type": 1, "components": [
                {"type": 2, "style": 3, "custom_id": f"cool:in:{key}", "label": "방금 입장함"},
                {"type": 2, "style": 2, "custom_id": f"cool:snooze:{key}", "label": "1시간 뒤 다시 알림"},
                {"type": 2, "style": 2, "custom_id": f"cool:stop:{key}", "label": "알림 끄기"}]}]
            bot.log(f"쿨타임 알림: {key}")
            if not bot.DRY:
                try:
                    _dm(uid, {"content": text, "components": comps, "allowed_mentions": {"parse": []}})
                except RuntimeError as err:  # DM 막힘(50007 등) → 일정 채널에서 그 사람만 멘션
                    bot.log(f"DM 실패 → 채널 멘션 ({str(err)[:80]})")
                    if fallback is None:
                        fallback = conf(cfg)[0].get("fallback_channel_id") or bot.poll_channel(cfg)
                    bot.api("POST", f"/channels/{fallback}/messages", {
                        "content": f"<@{uid}> " + text.replace("아래 **방금 입장함**", "레이드 입장 버튼")
                                   + "\n-# DM이 막혀 있어 여기로 알려 드렸어요.",
                        "allowed_mentions": {"users": [str(uid)]}})
            e["sent"] = True
            e.pop("snooze", None)
            sent += 1
            changed = True
        if not mine:
            users.pop(uid)
            changed = True
    if changed:
        bot.save_state(st)
    return sent
