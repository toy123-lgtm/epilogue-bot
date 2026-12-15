#!/usr/bin/env python3
"""대나무숲 (익명 고백) 기능 — epilogue_live.py에서 불러 씀.

흐름: /대나무숲 또는 [✍️ 익명으로 쓰기] 버튼 → 입력창 → 봇이 대신 게시(작성자 표시 없음)
- 검수 모드: review_channel_id가 있으면 운영진 채널에 먼저 올려 [게시]/[반려] 버튼으로 결정, 없으면 바로 게시
- 금칙어·링크·도배(쿨타임)·차단 확인, 게시글마다 [🚩 신고] 버튼 (신고가 쌓이면 운영진 로그 채널에 알림 + [삭제] 버튼)
- 작성자는 기록(state)에 보관 → 악용 시 운영진만 /대숲확인으로 조회(조회하면 로그 채널에 남음). retention_days 지나면 기록 삭제
- 길드원에게는 '완전 익명'이 아니라 '악용 시 운영진이 확인할 수 있음'이라고 안내 (panel_text)

기록 위치: state["confess"] (서버 EPILOGUE_STATE 파일, 저장소에는 올라가지 않음)
"""
import random
import re
import time

import epilogue_bot as bot

DEFAULTS = {
    "enabled": False,
    "channel_id": "",
    "review_channel_id": "",
    "log_channel_id": "",
    "cooldown_min": 5,
    "min_len": 5,
    "max_len": 1000,
    "banned_words": [],
    "block_links": True,
    "report_threshold": 3,
    "retention_days": 30,
    "reveal_pct": 3,  # 글마다 이 확률(%)로 작성자 실명 공개
}
LINK_RE = re.compile(r"https?://|discord\.gg/|www\.", re.I)
DAY_MS = 86400 * 1000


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
    return ("🎋 **대나무숲**\n"
            "아래 버튼(또는 `/대나무숲`)으로 글을 쓰면 봇이 작성자 표시 없이 대신 올려 줘요.\n"
            f"• 기본은 익명이에요. 단, **글마다 {c['reveal_pct']}% 확률로 작성자 이름이 공개돼요.** (쓰기 전에 꼭 알아 두세요!)\n"
            "• 다만 욕설·비방·특정인 저격·도배 등 악용이 있으면 운영진이 작성자를 확인할 수 있어요 "
            f"(기록은 {c['retention_days']}일 뒤 삭제).\n"
            "• 부적절한 글은 [🚩 신고]를 눌러 주세요.")


def panel(cfg):
    return {"content": panel_text(cfg),
            "components": [{"type": 1, "components": [
                {"type": 2, "style": 1, "label": "✍️ 익명으로 쓰기", "custom_id": "cf:write"}]}],
            "allowed_mentions": {"parse": []}}


def _st():
    st = bot.load_state()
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
    wait = c["last"].get(uid, 0) + cf["cooldown_min"] * 60000 - now
    if wait > 0:
        return f"연속 작성은 {cf['cooldown_min']}분 간격으로 가능해요. {wait // 60000 + 1}분 뒤에 다시 써 주세요."
    low = text.lower()
    if any(w and w.lower() in low for w in cf["banned_words"]):
        return "사용할 수 없는 표현이 들어 있어요. 고쳐서 다시 써 주세요."
    if cf["block_links"] and LINK_RE.search(text):
        return "링크는 올릴 수 없어요."
    return None


def reveal_roll(cfg, rnd=random.random):
    """게시 순간 한 번 뽑음: reveal_pct% 확률로 True (실명 공개)."""
    return rnd() * 100 < conf(cfg)["reveal_pct"]


def _embed(n, text, revealed_uid=None):
    e = {"title": f"🎋 대나무숲 #{n}", "description": text, "color": 0x5B8C5A}
    if revealed_uid:
        e["title"] = f"🎉 대나무숲 #{n} — 실명 공개!"
        e["color"] = 0xE0A030
        e["footer"] = {"text": "확률 당첨으로 작성자가 공개된 글이에요"}
        e["description"] = f"{text}\n\n✍️ 작성자: <@{revealed_uid}>"
    return e


def _btn(label, cid, style=2):
    return {"type": 2, "style": style, "label": label, "custom_id": cid}


def _post_public(cfg, n, text, revealed_uid=None):
    cf = conf(cfg)
    msg = bot.api("POST", f"/channels/{cf['channel_id']}/messages", {
        "embeds": [_embed(n, text, revealed_uid)],
        "components": [{"type": 1, "components": [_btn("🚩 신고", f"cf:rep:{n}")]}],
        "allowed_mentions": {"parse": []}})
    return msg["id"]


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


def submit(cfg, uid, text):
    """입력창 제출 처리. 사용자에게 보여줄 안내 문장을 돌려줌."""
    cf = conf(cfg)
    if not active(cfg):
        return "대나무숲이 아직 켜져 있지 않아요."
    uid = str(uid)
    text = (text or "").strip()
    st, c = _st()
    now = now_ms()
    purge(cfg, c, now)
    why = validate(cfg, c, uid, text, now)
    if why:
        bot.save_state(st)  # purge 결과 반영
        return why
    n = c["next"]
    c["next"] = n + 1
    e = {"u": uid, "at": now, "text": text, "rep": []}
    c["entries"][str(n)] = e
    c["last"][uid] = now
    if cf["review_channel_id"]:
        e["st"] = "pending"
        if not bot.DRY:
            m = bot.api("POST", f"/channels/{cf['review_channel_id']}/messages", {
                "content": "📝 대나무숲 검수 요청 (작성자는 표시되지 않아요)",
                "embeds": [_embed(n, text)],
                "components": [{"type": 1, "components": [_btn("✅ 게시", f"cf:ok:{n}", 3), _btn("❌ 반려", f"cf:no:{n}", 4)]}],
                "allowed_mentions": {"parse": []}})
            e["rv"] = m["id"]
        note = f"#{n} 글을 접수했어요. 운영진 확인 후 올라가고, {cf['reveal_pct']}% 확률로 작성자 이름이 공개될 수 있어요."
    else:
        e["st"] = "posted"
        e["rv_name"] = reveal_roll(cfg)
        if not bot.DRY:
            e["msg"] = _post_public(cfg, n, text, uid if e["rv_name"] else None)
        note = f"#{n} 글을 올렸어요." + (" 🎉 당첨! 이번 글은 작성자 이름이 공개됐어요." if e["rv_name"] else " (이번엔 익명으로 올라갔어요)")
    bot.save_state(st)
    return note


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
            e["msg"] = _post_public(cfg, n, e["text"], e["u"] if e["rv_name"] else None)
        who = f"✅ <@{uid}>님이 게시함"
    else:
        e["st"] = "rejected"
        who = f"❌ <@{uid}>님이 반려함"
    bot.save_state(st)
    return who, who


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
    bot.save_state(st)
    if k == 1 or k == th:
        link = ""
        if e.get("msg"):
            link = f"https://discord.com/channels/{cfg['guild_id']}/{conf(cfg)['channel_id']}/{e['msg']}"
        flag = "‼️ 기준 도달" if k >= th else "첫 신고"
        _log(cfg, f"🚩 대나무숲 #{n} 신고 {k}건 ({flag})\n{link}\n내용 확인 후 필요하면 [삭제]를 눌러 주세요. 작성자는 `/대숲확인 {n}`로 볼 수 있어요.",
             [{"type": 1, "components": [_btn("🗑 삭제", f"cf:del:{n}", 4)]}])
    return "신고했어요. 운영진이 확인할게요."


def delete(cfg, n, uid, roles):
    if not is_staff(cfg, roles):
        return "운영진만 누를 수 있어요."
    st, c = _st()
    e = c["entries"].get(str(n))
    if not e:
        return "기록이 없는 글이에요."
    if e.get("msg") and not bot.DRY:
        try:
            bot.api("DELETE", f"/channels/{conf(cfg)['channel_id']}/messages/{e['msg']}", reason="대나무숲 신고 삭제")
        except Exception as ex:  # 이미 지워졌어도 기록은 정리
            bot.log(f"대숲 삭제 호출 실패(이미 지웠을 수 있음): {str(ex)[:80]}")
    e["st"] = "removed"
    bot.save_state(st)
    return f"#{n} 글을 삭제했어요."


def lookup(cfg, n, uid, roles):
    """운영진 전용 작성자 조회. 조회 사실은 로그 채널에 남김."""
    if not is_staff(cfg, roles):
        return "운영진만 쓸 수 있어요."
    st, c = _st()
    e = c["entries"].get(str(n))
    if not e:
        return f"#{n} 기록이 없어요 (번호가 틀렸거나 {conf(cfg)['retention_days']}일이 지나 삭제됨)."
    _log(cfg, f"🔎 <@{uid}>님이 대나무숲 #{n} 작성자를 조회했어요.")
    names = {"pending": "검수 대기", "posted": "게시됨", "rejected": "반려됨", "removed": "삭제됨"}
    return (f"#{n} 작성자: <@{e['u']}> (`{e['u']}`)\n상태: {names.get(e['st'], e['st'])} · 신고 {len(e['rep'])}건 · "
            f"<t:{e['at'] // 1000}:f>\n내용: {e['text'][:300]}")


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
    bot.save_state(st)
    _log(cfg, f"🛡 <@{uid}>님이 {msg}")
    return msg
