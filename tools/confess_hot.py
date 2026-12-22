"""대나무숲 '이달의 핫이슈' 추출 (읽기 전용, 서버에서 실행).

디스코드 대나무숲 채널(+답글 스레드)에 이미 공개된 글만 읽는다. 서버 기록 파일(confess_state.json)의
작성자 정보는 열지 않는다. 출력은 ① 이름별 언급 글 수 ② 실명 공개(3% 당첨) 글 ③ 검토용 파일(작성자 없음).

사용: cd ~/epilogue-bot && set -a && . /etc/epilogue-bot.env && set +a \
      && .venv/bin/python tools/confess_hot.py epilogue_config.json [YYYY-MM] [상위N] [제외할 이름,쉼표로]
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


def members(cfg, staff=None):
    """staff(set)를 주면 운영진 역할을 가진 사람 ID를 거기에 채움."""
    sr = set(map(str, cfg.get("staff_role_ids") or []))
    out, after = {}, "0"
    while True:
        b = bot.api("GET", f"/guilds/{cfg['guild_id']}/members?limit=1000&after={after}") or []
        for m in b:
            raw = m.get("nick") or m["user"].get("global_name") or m["user"]["username"]
            out[m["user"]["id"]] = raw.split("/")[0].strip()
            if staff is not None and sr & set(m.get("roles") or []):
                staff.add(m["user"]["id"])
        if len(b) < 1000:
            return out
        after = b[-1]["user"]["id"]


def top_writer(cfg, month, names, skip):
    """이달 최다 작성자 1위만 출력(글 번호·내용과 연결 안 함). 서버의 작성자 기록은 보관 기간(30일) 안의 글만 있음."""
    import os
    import epilogue_confess as cf
    path = cf.state_path()
    if not os.path.exists(path):
        print("\n## 최다 작성자: 기록 파일 없음")
        return
    extra_skip = set(sys.argv[4].split(",")) if len(sys.argv) > 4 else set()
    entries = (json.load(open(path, encoding="utf-8")).get("confess") or {}).get("entries") or {}
    kst = datetime.timezone(datetime.timedelta(hours=9))
    cnt = collections.Counter()
    for e in entries.values():
        if e.get("st") != "posted":
            continue
        if month and datetime.datetime.fromtimestamp(e["at"] / 1000, kst).strftime("%Y-%m") != month:
            continue
        if e["u"] in skip or names.get(e["u"]) in extra_skip:
            continue
        cnt[e["u"]] += 1
    print("\n## 최다 작성자 (운영진·제외 이름 빼고 1위만, 익명 보호를 위해 비공개로 다룰 것 — 당첨자에게 먼저 개인 연락해 동의받은 뒤 공개)")
    if not cnt:
        print("- 기록 없음")
        return
    best = cnt.most_common(1)[0][1]
    tied = [u for u, c in cnt.items() if c == best]
    print(f"- {names.get(tied[0], tied[0])}: {best}건" + (f" (동점 {len(tied)}명)" if len(tied) > 1 else ""))
    print("- 서버 기록은 최근 30일치만 남아 있어 그 이전 글은 집계되지 않아요.")


def main():
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    month = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != "all" else None
    topn = int(sys.argv[3]) if len(sys.argv) > 3 else 10
    ch = cfg["confess"]["channel_id"]
    staff = set()
    names = members(cfg, staff)
    msgs = fetch_messages(ch)
    for t in thread_ids(cfg, ch):
        msgs += fetch_messages(t)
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
                      "reply": "답글" in title})
    posts.sort(key=lambda p: p["when"])
    # 이름 언급 집계: 글 하나에 같은 이름이 여러 번 나와도 1회. 2글자 미만·흔한 단어와 겹치는 이름은 수동 확인 필요.
    uniq = {n for n in names.values() if len(n) >= 2}
    cnt, hit = collections.Counter(), collections.defaultdict(list)
    for p in posts:
        for n in uniq:
            if n in p["text"]:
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
    top_writer(cfg, month, names, staff)
    with open("confess_hot_review.md", "w", encoding="utf-8") as f:
        f.write(f"# 검토용 ({label}) — 작성자 정보 없음\n")
        for n, _ in cnt.most_common(topn):
            f.write(f"\n## {n}\n")
            for p in hit[n]:
                f.write(f"- #{p['n']} {p['when']:%m/%d}: {p['text'][:400]}\n")
    print("\n(상위 언급 이름이 나온 글 원문은 confess_hot_review.md에 저장 — 비하·험담 여부는 읽어 보고 걸러 주세요)")


if __name__ == "__main__":
    main()
