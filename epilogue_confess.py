#!/usr/bin/env python3
"""대나무숲 (익명 고백) 기능 — epilogue_live.py에서 불러 씀.

흐름: /대나무숲 또는 [✍️ 익명으로 쓰기] 버튼 → 입력창 → 봇이 대신 게시(작성자 표시 없음)
- 검수 모드: review_channel_id가 있으면 운영진 채널에 먼저 올려 [게시]/[반려] 버튼으로 결정, 없으면 바로 게시
- 금칙어·링크·도배(쿨타임)·차단 확인, 게시글마다 [🚩 신고] 버튼 (신고가 쌓이면 운영진 로그 채널에 알림 + [삭제] 버튼)
- 작성자는 기록(state)에 보관 → 악용 시 운영진만 /대숲확인으로 조회(조회하면 로그 채널에 남음). retention_days 지나면 기록 삭제
- 길드원에게는 '완전 익명'이 아니라 '악용 시 운영진이 확인할 수 있음'이라고 안내 (panel_text)

기록 위치: EPILOGUE_STATE 파일과 같은 폴더의 confess_state.json (서버에만 있고 저장소에는 올라가지 않음).
주기 작업(auto)의 기록 파일과 분리해, 그 작업이 길어져도 대나무숲 글이 줄 서지 않게 함.
"""
import json
import os
import random
import re
import threading
import time

import epilogue_bot as bot

DEFAULTS = {
    "enabled": False,
    "channel_id": "",
    "review_channel_id": "",
    "log_channel_id": "",
    "cooldown_sec": 30,
    "min_len": 5,
    "max_len": 1000,
    "banned_words": [],
    "block_links": True,
    "report_threshold": 3,
    "retention_days": 30,
    "reveal_pct": 3,  # 글마다 이 확률(%)로 작성자 실명 공개
    "lookup_user_ids": [],  # 작성자 조회(/대숲확인)를 쓸 수 있는 사용자 ID. 비어 있으면 아무도 못 씀
}
LINK_RE = re.compile(r"https?://|discord\.gg/|www\.", re.I)
DAY_MS = 86400 * 1000


QUIET = "\0quiet"  # submit이 돌려주면 확인 메시지 없이 조용히 끝냄 (글이 채널에 올라간 것으로 충분)


def conf(cfg):
    c = dict(DEFAULTS)
    c.update(cfg.get("confess") or {})
    return c


def active(cfg):
    c = conf(cfg)
    return bool(c["enabled"] and c["channel_id"])


def now_ms():
    return int(time.time() * 1000)


def is_staff(cfg, roles):
    return bool(set(map(str, roles)) & set(map(str, cfg.get("staff_role_ids") or [])))


def panel_text(cfg):
    c = conf(cfg)
    return ("🎋 **대나무숲** — 버튼이나 `/대나무숲`으로 익명 글쓰기\n"
            f"-# {c['reveal_pct']}% 확률로 이름이 공개돼요. 운영진은 작성자를 확인할 수 있고, 비방·욕설은 조치해요.")


def panel(cfg):
    return {"content": panel_text(cfg),
            "components": [{"type": 1, "components": [
                {"type": 2, "style": 1, "label": "✍️ 익명으로 쓰기", "custom_id": "cf:write"}]}],
            "allowed_mentions": {"parse": []}}


LOCK = threading.RLock()  # 대나무숲 기록 읽기-쓰기를 한 번에 하나씩 (주기 작업과는 별개)


def state_path():
    return os.path.join(os.path.dirname(os.path.abspath(bot.STATE_PATH)), "confess_state.json")


def _load():
    try:
        with open(state_path(), encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        st = {}
    if not st.get("mig"):
        _migrate(st)
    return st


def _migrate(st):
    """분리 전(주기 작업 기록 파일 안)에 쌓인 대숲 기록을 한 번 합침. 글 번호가 겹치지 않게 번호는 큰 쪽부터 이어감."""
    try:
        old = (bot.load_state() or {}).get("confess") or {}
    except Exception:  # 읽는 순간 주기 작업이 쓰는 중이면 다음에 다시 시도
        return
    c = st.setdefault("confess", {})
    c["next"] = max(int(c.get("next", 1)), int(old.get("next", 1)))
    for k in ("entries", "blocked", "last"):
        mine = c.setdefault(k, {})
        for key, v in (old.get(k) or {}).items():
            mine.setdefault(key, v)
    st["mig"] = True


def _save(st):
    if bot.DRY:
        bot.log("대숲 기록 저장 생략(미리보기)")
        return
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, state_path())  # 쓰는 도중 읽혀도 깨지지 않게 통째로 교체


def locked(fn):
    def wrap(*a, **k):
        with LOCK:
            return fn(*a, **k)
    wrap.__name__ = fn.__name__
    wrap.__doc__ = fn.__doc__
    return wrap


def _st():
    st = _load()
    c = st.setdefault("confess", {})
    c.setdefault("next", 1)
    c.setdefault("entries", {})
    c.setdefault("blocked", {})
    c.setdefault("last", {})
    return st, c


def purge(cfg, c, now=None):
    """보관 기간이 지난 작성자 기록 삭제 (번호는 이어서 씀)."""
    now = now or now_ms()
    limit = now - conf(cfg)["retention_days"] * DAY_MS
    for k in [k for k, e in c["entries"].items() if e["at"] < limit]:
        del c["entries"][k]
    for k in [k for k, t in c["last"].items() if t < limit]:
        del c["last"][k]


def validate(cfg, c, uid, text, now=None):
    """보낼 수 있으면 None, 아니면 사용자에게 보여줄 이유."""
    cf = conf(cfg)
    now = now or now_ms()
    text = (text or "").strip()
    if uid in c["blocked"]:
        return "지금은 대나무숲 이용이 제한되어 있어요. 궁금하면 운영진에게 문의해 주세요."
    if len(text) < cf["min_len"]:
        return f"내용이 너무 짧아요 ({cf['min_len']}자 이상)."
    if len(text) > cf["max_len"]:
        return f"내용이 너무 길어요 ({cf['max_len']}자 이하, 지금 {len(text)}자)."
    wait = c["last"].get(uid, 0) + cf["cooldown_sec"] * 1000 - now
    if wait > 0:
        return f"연속 작성은 {cf['cooldown_sec']}초 간격으로 가능해요. {wait // 1000 + 1}초 뒤에 다시 써 주세요."
    low = text.lower()
    if any(w and w.lower() in low for w in cf["banned_words"]):
        return "사용할 수 없는 표현이 들어 있어요. 고쳐서 다시 써 주세요."
    if cf["block_links"] and LINK_RE.search(text):
        return "링크는 올릴 수 없어요."
    return None


def reveal_roll(cfg, rnd=random.random):
    """게시 순간 한 번 뽑음: reveal_pct% 확률로 True (실명 공개)."""
    return rnd() * 100 < conf(cfg)["reveal_pct"]


def _embed(n, text, revealed_uid=None, parent=None):
    e = {"title": f"🎋 대나무숲 #{n}", "description": text, "color": 0x5B8C5A}
    if parent:
        e["title"] = f"💬 답글 #{n}"
    if revealed_uid:
        e["title"] = (f"🎉 답글 #{n} — 실명 공개!" if parent else f"🎉 대나무숲 #{n} — 실명 공개!")
        e["color"] = 0xE0A030
        e["footer"] = {"text": "확률 당첨으로 작성자가 공개된 글이에요"}
        e["description"] = f"{text}\n\n✍️ 작성자: <@{revealed_uid}>"
    return e


def _btn(label, cid, style=2):
    return {"type": 2, "style": style, "label": label, "custom_id": cid}


def _row(root, parent=None, write=False):
    """원글에는 [💬 답글], 가장 최근 글에는 [✍️ 글쓰기]도 함께. 스레드 안 답글에는 버튼 없음. (신고는 메시지 우클릭 앱 메뉴)"""
    if parent:
        return []
    btns = ([_btn("✍️ 글쓰기", "cf:write")] if write else []) + [_btn("💬 답글", f"cf:reply:{root}")]
    return [{"type": 1, "components": btns}]


def _thread_for(cfg, c, parent):
    """원글의 답글 스레드(없으면 만들기). 만들 수 없으면 None."""
    pe = c["entries"].get(str(parent)) or {}
    if pe.get("th"):
        return pe["th"]
    if not pe.get("msg"):
        return None
    try:
        t = bot.api("POST", f"/channels/{conf(cfg)['channel_id']}/messages/{pe['msg']}/threads",
                    {"name": f"#{parent} 답글", "auto_archive_duration": 10080}, reason="대나무숲 답글 스레드")
    except Exception as ex:
        bot.log(f"답글 스레드 만들기 실패(채널 답장으로 대신 올림): {str(ex)[:80]}")
        return None
    if t:
        pe["th"] = t["id"]
        return t["id"]
    return None


def _post_public(cfg, c, n, text, revealed_uid=None, parent=None, parent_msg=None):
    """게시. 새 글은 채널에, 답글은 원글의 스레드 안에 올림(스레드를 못 만들면 채널에 답장 형태). 돌려주는 값: (메시지 id, 올린 채널 id)."""
    ch = conf(cfg)["channel_id"]
    body = {"embeds": [_embed(n, text, revealed_uid, parent)], "components": _row(n, parent, write=True),
            "allowed_mentions": {"parse": []}}
    if parent:
        th = _thread_for(cfg, c, parent)
        if th:
            return bot.api("POST", f"/channels/{th}/messages", body)["id"], th
        if parent_msg:
            body["message_reference"] = {"message_id": parent_msg, "fail_if_not_exists": False}
    res = bot.api("POST", f"/channels/{ch}/messages", body)
    if not res:  # api()는 404(없는 채널)를 None으로 돌려줌
        raise RuntimeError(f"대나무숲 채널({ch})을 찾을 수 없어요. 설정 confess.channel_id를 확인해 주세요")
    mid = res["id"]
    prev = c.get("latest")
    pe_prev = c["entries"].get(str(prev["n"])) if prev else None
    if prev and not parent and (pe_prev or {}).get("st") == "posted":  # 새 글이 올라오면 직전 최신 글에서는 [글쓰기]를 떼어 최신 글에만 남김
        try:
            bot.api("PATCH", f"/channels/{ch}/messages/{prev['msg']}", {"components": _row(prev["n"])})
        except Exception as ex:
            bot.log(f"이전 글 버튼 정리 실패(무시): {str(ex)[:80]}")
    if not parent:
        c["latest"] = {"n": n, "msg": mid}
    return mid, ch


def refresh_buttons(cfg):
    """한 번만: 이미 올라간 글의 버튼을 새 모양(최신 글만 글쓰기+답글, 나머지 답글)으로 정리. 실패한 글은 건너뜀."""
    with LOCK:
        st, c = _st()
        if c.get("ui_v") == 4 or not active(cfg):
            return 0
        n_done = 0
        roots = [int(k) for k, e in c["entries"].items() if e.get("st") == "posted" and e.get("msg") and not e.get("p")]
        newest = max(roots) if roots else None
        for k, e in c["entries"].items():
            if e.get("st") != "posted" or not e.get("msg"):
                continue
            try:
                bot.api("PATCH", f"/channels/{e.get('ch') or conf(cfg)['channel_id']}/messages/{e['msg']}",
                        {"components": _row(int(k), e.get("p"), write=int(k) == newest)})
                n_done += 1
            except Exception as ex:
                bot.log(f"옛 버튼 정리 실패(건너뜀): {str(ex)[:80]}")
        if newest is not None:
            c["latest"] = {"n": newest, "msg": c["entries"][str(newest)]["msg"]}
        c["ui_v"] = 4
        _save(st)
        return n_done


def _public_args(c, e):
    par = e.get("p")
    pm = c["entries"].get(str(par), {}).get("msg") if par else None
    return {"parent": par, "parent_msg": pm}


def _log(cfg, text, components=None):
    cf = conf(cfg)
    ch = cf["log_channel_id"] or cfg.get("log_channel_id") or cfg.get("report_channel_id")
    if not ch or bot.DRY:
        bot.log("대숲 로그: " + text.splitlines()[0])
        return
    body = {"content": text[:1900], "allowed_mentions": {"parse": []}}
    if components:
        body["components"] = components
    bot.api("POST", f"/channels/{ch}/messages", body)


@locked
def submit(cfg, uid, text, parent=None):
    """입력창 제출 처리. 사용자에게 보여줄 안내 문장을 돌려줌."""
    cf = conf(cfg)
    if not active(cfg):
        return "대나무숲이 아직 켜져 있지 않아요."
    uid = str(uid)
    text = (text or "").strip()
    st, c = _st()
    now = now_ms()
    purge(cfg, c, now)
    pe = c["entries"].get(str(parent)) if parent else None
    if parent and (not pe or pe.get("st") != "posted"):
        _save(st)
        return "답글을 달 글이 이미 내려갔거나 기록이 없어요."
    why = validate(cfg, c, uid, text, now)
    if why:
        _save(st)  # purge 결과 반영
        return why
    n = c["next"]
    c["next"] = n + 1
    e = {"u": uid, "at": now, "text": text, "rep": []}
    if parent:
        e["p"] = int(parent)
    c["entries"][str(n)] = e
    c["last"][uid] = now
    if cf["review_channel_id"]:
        e["st"] = "pending"
        if not bot.DRY:
            m = bot.api("POST", f"/channels/{cf['review_channel_id']}/messages", {
                "content": "📝 대나무숲 검수 요청 (작성자는 표시되지 않아요)",
                "embeds": [_embed(n, text, None, e.get("p"))],
                "components": [{"type": 1, "components": [_btn("✅ 게시", f"cf:ok:{n}", 3), _btn("❌ 반려", f"cf:no:{n}", 4)]}],
                "allowed_mentions": {"parse": []}})
            e["rv"] = m["id"]
        note = f"#{n} 접수했어요. 운영진 확인 후 올라가요."
    else:
        e["st"] = "posted"
        e["rv_name"] = reveal_roll(cfg)
        if not bot.DRY:
            try:
                e["msg"], e["ch"] = _post_public(cfg, c, n, text, uid if e["rv_name"] else None, **_public_args(c, e))
            except Exception as ex:  # 게시 실패: 번호·쿨타임을 되돌려 글이 빈 기록으로 남지 않게 함
                bot.log(f"대숲 게시 실패: {str(ex)[:120]}")
                del c["entries"][str(n)]
                c["next"] = n
                c["last"].pop(uid, None)
                _save(st)
                return "글을 올리지 못했어요. 잠시 뒤 다시 시도하거나 운영진에게 알려 주세요."
        note = QUIET
    _save(st)
    return note


@locked
def review(cfg, n, approve, uid, roles, review_msg_id=None):
    """검수 버튼. 운영진만. 돌려주는 값: (사용자 안내, 검수 메시지에 덮어쓸 문구 또는 None)."""
    if not is_staff(cfg, roles):
        return "운영진만 누를 수 있어요.", None
    st, c = _st()
    e = c["entries"].get(str(n))
    if not e:
        return "이미 기록이 지워진 글이에요.", None
    if e["st"] != "pending":
        return f"이미 처리된 글이에요 ({'게시됨' if e['st'] == 'posted' else '반려됨'}).", None
    if approve:
        e["st"] = "posted"
        e["rv_name"] = reveal_roll(cfg)
        if not bot.DRY:
            e["msg"], e["ch"] = _post_public(cfg, c, n, e["text"], e["u"] if e["rv_name"] else None, **_public_args(c, e))
        who = f"✅ <@{uid}>님이 게시함"
    else:
        e["st"] = "rejected"
        who = f"❌ <@{uid}>님이 반려함"
    _save(st)
    return who, who


def find_by_msg(cfg, msg_id):
    st, c = _st()
    for k, e in c["entries"].items():
        if e.get("msg") == str(msg_id):
            return int(k)
    return None


@locked
def report_msg(cfg, msg_id, uid):
    """메시지 우클릭 → 앱 → '대나무숲 신고'에서 호출."""
    n = find_by_msg(cfg, msg_id)
    if n is None:
        return "대나무숲 글이 아니에요."
    return report(cfg, n, uid)


@locked
def report(cfg, n, uid):
    st, c = _st()
    e = c["entries"].get(str(n))
    if not e or e.get("st") != "posted":
        return "이미 내려갔거나 기록이 없는 글이에요."
    uid = str(uid)
    if uid == e["u"]:
        return "내가 쓴 글은 신고할 수 없어요."
    if uid in e["rep"]:
        return "이미 신고했어요."
    e["rep"].append(uid)
    k, th = len(e["rep"]), conf(cfg)["report_threshold"]
    _save(st)
    if k == 1 or k == th:
        link = ""
        if e.get("msg"):
            link = f"https://discord.com/channels/{cfg['guild_id']}/{e.get('ch') or conf(cfg)['channel_id']}/{e['msg']}"
        flag = "‼️ 기준 도달" if k >= th else "첫 신고"
        _log(cfg, f"🚩 대나무숲 #{n} 신고 {k}건 ({flag})\n{link}\n내용 확인 후 필요하면 [숨김]을 눌러 주세요. 작성자는 `/대숲확인 {n}`로 볼 수 있어요.",
             [{"type": 1, "components": [_btn("🙈 숨김", f"cf:del:{n}", 4)]}])
    return "신고했어요. 운영진이 확인할게요."


def is_owner(cfg, uid):
    """작성자 조회·글 삭제는 운영진 역할이 아니라 지정한 사용자 ID(lookup_user_ids)만."""
    return str(uid) in set(map(str, conf(cfg)["lookup_user_ids"]))


@locked
def hide(cfg, n, uid, roles=None):
    """글(또는 답글) 숨김. 채널 메시지 내용을 '숨김 처리된 글입니다'로 바꾸고 버튼을 뗌.
    답글 스레드와 기존 답글은 그대로 두고, 기록(작성자·본문)도 유지(상태만 hidden). 숨긴 글에는 새 답글을 달 수 없음."""
    if not is_owner(cfg, uid):
        return "대숲 글 숨김은 지정된 1명만 쓸 수 있어요."
    st, c = _st()
    e = c["entries"].get(str(n))
    if not e:
        return "기록이 없는 글이에요."
    if e.get("st") == "hidden":
        return f"#{n} 글은 이미 숨김 처리된 상태예요."
    if e.get("st") != "posted":
        return f"#{n} 글은 게시된 글이 아니라 숨길 수 없어요."
    if e.get("msg") and not bot.DRY:
        title = f"💬 답글 #{n}" if e.get("p") else f"🎋 대나무숲 #{n}"
        try:
            bot.api("PATCH", f"/channels/{e.get('ch') or conf(cfg)['channel_id']}/messages/{e['msg']}",
                    {"embeds": [{"title": title, "description": "🙈 숨김 처리된 글입니다", "color": 0x808080}],
                     "components": [], "allowed_mentions": {"parse": []}})
        except Exception as ex:
            return f"메시지를 바꾸지 못했어요(이미 지워졌거나 권한 문제): {str(ex)[:80]}"
    e["st"] = "hidden"
    _save(st)
    _log(cfg, f"🙈 <@{uid}>님이 대나무숲 #{n} 글을 숨김 처리했어요.")
    return f"#{n} 글을 숨김 처리했어요. (답글과 작성자 기록은 그대로예요)"


@locked
def lookup(cfg, n, uid, roles):
    """작성자 조회. 운영진 역할이 아니라 지정한 사용자 ID(lookup_user_ids)만 가능. 조회 사실은 로그 채널에 남김."""
    if str(uid) not in set(map(str, conf(cfg)["lookup_user_ids"])):
        return "작성자 조회는 지정된 1명만 쓸 수 있어요."
    st, c = _st()
    e = c["entries"].get(str(n))
    if not e:
        return f"#{n} 기록이 없어요 (번호가 틀렸거나 {conf(cfg)['retention_days']}일이 지나 삭제됨)."
    _log(cfg, f"🔎 <@{uid}>님이 대나무숲 #{n} 작성자를 조회했어요.")
    names = {"pending": "검수 대기", "posted": "게시됨", "rejected": "반려됨", "removed": "삭제됨", "hidden": "숨김 처리됨"}
    return (f"#{n} 작성자: <@{e['u']}> (`{e['u']}`)\n상태: {names.get(e['st'], e['st'])} · 신고 {len(e['rep'])}건 · "
            f"<t:{e['at'] // 1000}:f>\n내용: {e['text'][:300]}")


@locked
def set_block(cfg, target, unblock, uid, roles):
    if not is_staff(cfg, roles):
        return "운영진만 쓸 수 있어요."
    st, c = _st()
    t = str(target)
    if unblock:
        c["blocked"].pop(t, None)
        msg = f"<@{t}>님의 대나무숲 제한을 풀었어요."
    else:
        c["blocked"][t] = now_ms()
        msg = f"<@{t}>님의 대나무숲 이용을 제한했어요."
    _save(st)
    _log(cfg, f"🛡 <@{uid}>님이 {msg}")
    return msg


# 채널 권한: 일반 채팅·스레드 막기 (봇은 직접 글을 올릴 수 있게 허용)
SEND, CREATE_PUB, CREATE_PRIV, SEND_THREAD = 1 << 11, 1 << 35, 1 << 36, 1 << 38
VIEW, EMBED, READ_HIST = 1 << 10, 1 << 14, 1 << 16
LOCK_DENY = SEND | CREATE_PUB | CREATE_PRIV | SEND_THREAD


@locked
def lock_channel(cfg, uid, roles):
    """운영진 전용. @everyone의 채팅·스레드 만들기를 막고 봇만 허용. 권한이 모자라면 필요한 설정을 안내."""
    if not is_staff(cfg, roles):
        return "운영진만 쓸 수 있어요."
    ch = conf(cfg)["channel_id"]
    if not ch:
        return "먼저 설정(confess.channel_id)에 대나무숲 채널 ID를 넣어 주세요."
    gid = str(cfg["guild_id"])
    try:
        me = bot.api("GET", "/users/@me")["id"]
        chan = bot.api("GET", f"/channels/{ch}") or {}
        cur = {o["id"]: o for o in chan.get("permission_overwrites", [])}
        ev = cur.get(gid, {"allow": "0", "deny": "0"})
        bot.api("PUT", f"/channels/{ch}/permissions/{gid}", {
            "type": 0, "allow": str(int(ev["allow"]) & ~LOCK_DENY), "deny": str(int(ev["deny"]) | LOCK_DENY)},
            reason="대나무숲 채널 잠금")
        mo = cur.get(me, {"allow": "0", "deny": "0"})
        allow = int(mo["allow"]) | SEND | EMBED | VIEW | READ_HIST | CREATE_PUB | SEND_THREAD
        bot.api("PUT", f"/channels/{ch}/permissions/{me}", {
            "type": 1, "allow": str(allow), "deny": str(int(mo["deny"]) & ~allow)}, reason="대나무숲 채널 잠금")
    except Exception as ex:
        return ("자동 잠금에 실패했어요(봇에 '역할 관리'(또는 채널 관리) 권한이 필요해요). 채널 권한을 직접 설정해 주세요:\n"
                "@everyone: 메시지 보내기·공개/비공개 스레드 만들기·스레드에서 메시지 보내기 ❌ / "
                "봇: 채널 보기·메시지 보내기·링크 첨부(임베드)·공개 스레드 만들기·스레드에서 메시지 보내기 ✅\n" + f"(오류: {str(ex)[:120]})")
    _log(cfg, f"🔒 <@{uid}>님이 대나무숲 채널을 잠갔어요 (일반 채팅 금지, 봇만 글 올림).")
    return "채널을 잠갔어요. 이제 일반 채팅은 막히고 봇 버튼으로만 글·답글을 쓸 수 있어요."
