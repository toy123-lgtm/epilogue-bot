"""대나무숲 '이달의 핫이슈' 추출 (읽기 전용, 서버에서 실행).

디스코드 대나무숲 채널(+답글 스레드)에 이미 공개된 글만 읽는다. 서버 기록 파일(confess_state.json)의
작성자 정보는 열지 않는다. 출력은 ① 이름별 언급 글 수 ② 실명 공개(3% 당첨) 글 ③ 검토용 파일(작성자 없음).

사용: cd ~/epilogue-bot && set -a && . /etc/epilogue-bot.env && set +a \
      && .venv/bin/python tools/confess_hot.py epilogue_config.json [YYYY-MM] [상위N] [제외할 이름,쉼표로] [별칭파일]
"""
import collections
import datetime
import json
import re
import sys

sys.path.insert(0, ".")
import epilogue_bot as bot  # noqa: E402

NUM_RE = re.compile(r"#(\d+)")


def snowflake_time(sf):
    return datetime.datetime.fromtimestamp(((int(sf) >> 22) + 1420070400000) / 1000, datetime.timezone.utc)


def fetch_messages(ch):
    out, before = [], None
    while True:
        path = f"/channels/{ch}/messages?limit=100" + (f"&before={before}" if before else "")
        batch = bot.api("GET", path) or []
        out += batch
        if len(batch) < 100:
            return out
        before = batch[-1]["id"]


def thread_ids(cfg, ch):
    ids = {t["id"] for t in (bot.api("GET", f"/guilds/{cfg['guild_id']}/threads/active") or {}).get("threads", [])
           if t.get("parent_id") == ch}
    before = None
    while True:
        path = f"/channels/{ch}/threads/archived/public?limit=100" + (f"&before={before}" if before else "")
        r = bot.api("GET", path) or {}
        ts = r.get("threads", [])
        ids |= {t["id"] for t in ts}
        if not r.get("has_more") or not ts:
            return ids
        before = ts[-1]["thread_metadata"]["archive_timestamp"]


def members(cfg):
    out, after = {}, "0"
    while True:
        b = bot.api("GET", f"/guilds/{cfg['guild_id']}/members?limit=1000&after={after}") or []
        for m in b:
            raw = m.get("nick") or m["user"].get("global_name") or m["user"]["username"]
            out[m["user"]["id"]] = raw.split("/")[0].strip()
        if len(b) < 1000:
            return out
        after = b[-1]["user"]["id"]


TEST_RE = re.compile(r"^\s*(test|testing|테스트|ㅌㅅㅌ|ㅅㅌ)[\s\d!.~?ㅋ]*$", re.I)


def top_writer(cfg, month, names, present):
    """이달 최다 작성자 상위 8명 출력(글 번호·내용과 연결 안 함). 서버의 작성자 기록은 보관 기간(30일) 안의 글만 있음."""
    import os
    import epilogue_confess as cf
    path = cf.state_path()
    if not os.path.exists(path):
        print("\n## 최다 작성자: 기록 파일 없음")
        return
    extra_skip = {x.strip() for x in sys.argv[4].split(",")} if len(sys.argv) > 4 else set()
    entries = (json.load(open(path, encoding="utf-8")).get("confess") or {}).get("entries") or {}
    kst = datetime.timezone(datetime.timedelta(hours=9))
    cnt = collections.Counter()
    gone = tests = 0
    for e in entries.values():
        if e.get("st") != "posted":
            continue
        if month and datetime.datetime.fromtimestamp(e["at"] / 1000, kst).strftime("%Y-%m") != month:
            continue
        if names.get(e["u"]) in extra_skip:
            continue
        if e.get("msg") not in present:  # 채널에서 삭제된 글은 세지 않음
            gone += 1
            continue
        if TEST_RE.match(e.get("text", "")):  # '테스트'·'test'만 쓴 글
            tests += 1
            continue
        cnt[e["u"]] += 1
    print("\n## 최다 작성자 (지정한 이름 빼고 상위 8명, 익명 보호를 위해 비공개로 다룰 것 — 당첨자에게 먼저 개인 연락해 동의받은 뒤 공개)")
    if not cnt:
        print("- 기록 없음")
        return
    for u, c in cnt.most_common(8):
        print(f"- {names.get(u, u)}: {c}건")
    print(f"- 삭제돼 제외한 글 {gone}개, 테스트 글 제외 {tests}개")
    print("- 서버 기록은 최근 30일치만 남아 있어 그 이전 글은 집계되지 않아요.")


def main():
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    month = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != "all" else None
    topn = int(sys.argv[3]) if len(sys.argv) > 3 else 10
    ch = cfg["confess"]["channel_id"]
    names = members(cfg)
    msgs = fetch_messages(ch)
    for t in thread_ids(cfg, ch):
        msgs += fetch_messages(t)
    id2n = {}
    for m in msgs:
        if m["author"].get("bot") and m.get("embeds"):
            mm = NUM_RE.search(m["embeds"][0].get("title", ""))
            if mm:
                id2n[m["id"]] = mm.group(1)
    posts = []
    for m in msgs:
        if not m["author"].get("bot") or not m.get("embeds"):
            continue
        e = m["embeds"][0]
        title = e.get("title", "")
        if "대나무숲" not in title and "답글" not in title:
            continue
        when = snowflake_time(m["id"]).astimezone(datetime.timezone(datetime.timedelta(hours=9)))
        if month and when.strftime("%Y-%m") != month:
            continue
        desc = e.get("description", "")
        rev = re.search(r"\n\n✍️ 작성자: <@(\d+)>$", desc)
        text = desc[:rev.start()] if rev else desc
        posts.append({"n": NUM_RE.search(title).group(1) if NUM_RE.search(title) else "?", "when": when,
                      "text": text, "revealed": names.get(rev.group(1), rev.group(1)) if rev else None,
                      "reply": "답글" in title,
                      "parent": id2n.get((m.get("message_reference") or {}).get("message_id") or m.get("channel_id"))})
    posts.sort(key=lambda p: p["when"])
    # 이름 언급 집계: 글 하나에 같은 이름이 여러 번 나와도 1회. 2글자 미만·흔한 단어와 겹치는 이름은 수동 확인 필요.
    # 별칭 파일(서버에만 두는 confess_aliases.json, 저장소에 올리지 않음): {"리스크감수": ["리감"], "새싹대장": ["새싹", "새싺"]}
    # 별칭을 적은 이름은 본명+별칭 중 하나라도 글에 나오면 1건(한 글에서 여러 번 나와도 1건)으로 합쳐 셈.
    alias_path = sys.argv[5] if len(sys.argv) > 5 else "confess_aliases.json"
    try:
        aliases = json.load(open(alias_path, encoding="utf-8"))
    except FileNotFoundError:
        aliases = {}
    groups = {n: {n} for n in names.values() if len(n) >= 2}
    for canon, al in aliases.items():
        groups[canon] = {canon, *al} | groups.get(canon, set())
    # 별칭이 다른 사람의 본명과 겹치면 잘못 합쳐질 수 있으니 경고
    for canon, al in aliases.items():
        for a in al:
            for n in names.values():
                if n != canon and a in n:
                    print(f"(주의: 별칭 '{a}'가 다른 이름 '{n}'에도 들어 있어요)")
    cnt, hit = collections.Counter(), collections.defaultdict(list)
    for p in posts:
        for n, words in groups.items():
            if any(w in p["text"] for w in words):
                cnt[n] += 1
                hit[n].append(p)
    label = month or "전체"
    print(f"# 대나무숲 핫이슈 ({label}) — 글 {len(posts)}개")
    print("\n## 가장 많이 언급된 이름 (언급된 글 수)")
    for n, c in cnt.most_common(topn):
        print(f"- {n}: {c}")
    print("\n## 실명 공개(3% 당첨) 글")
    for p in posts:
        if p["revealed"]:
            print(f"- #{p['n']} {p['when']:%m/%d %H:%M} 작성자 {p['revealed']}: {p['text'][:300]}")
    top_writer(cfg, month, names, {m["id"] for m in msgs})
    # 작성자 없이 번호·본문만(답글은 원글 번호 표시). 3% 공개 글도 본문만. 맥락 분석용.
    with open("confess_hot_posts.md", "w", encoding="utf-8") as f:
        f.write(f"# 대나무숲 글 전체 ({label}) — 작성자 정보 없음\n")
        for p in posts:
            head = f"답글 #{p['n']} (원글 #{p['parent'] or '?'})" if p["reply"] else f"#{p['n']}"
            f.write(f"\n## {head} {p['when']:%m/%d %H:%M}\n{p['text']}\n")
    print("\n(글 전체는 confess_hot_posts.md에 저장 — 작성자 없음)")
    with open("confess_hot_review.md", "w", encoding="utf-8") as f:
        f.write(f"# 검토용 ({label}) — 작성자 정보 없음\n")
        for n, _ in cnt.most_common(topn):
            f.write(f"\n## {n}\n")
            for p in hit[n]:
                f.write(f"- #{p['n']} {p['when']:%m/%d}: {p['text'][:400]}\n")
    print("\n(상위 언급 이름이 나온 글 원문은 confess_hot_review.md에 저장 — 비하·험담 여부는 읽어 보고 걸러 주세요)")


if __name__ == "__main__":
    main()
