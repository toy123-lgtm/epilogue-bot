"""분배표 만들기 (시안): 계산과 화면 글만. 디스코드 호출·저장 없음.

계산 순서: 총 판매 - 수수료 - 판매 인센티브 - 지출 = 분배 기준 예산
          기준 예산 - 사람별 추가·감액 합계 = 기본분배 예산 → 참여 인원수로 나눔 (원 단위 버림, 남는 돈은 따로 표시)
          최종 수령 = 기본분 + 본인 추가·감액 + 본인 인센티브
항목: {"name", "price", "fee"(%), "inc"(%), "to"(인센 받을 사람 key 또는 None)}
참여자: {"key", "label"}  / 추가·감액: {key: 메소(음수=감액)}
"""
import epilogue_cool as cool

FEES = (("5% (기본)", 5), ("3%", 3), ("상점 0%", 0))
INCS = (("없음", 0), ("3%", 3), ("5%", 5), ("10%", 10))


def calc(items, spend, people, extras):
    total = sum(i["price"] for i in items)
    fee = sum(i["price"] * i["fee"] // 100 for i in items)
    inc_by = {}
    for i in items:
        if i.get("inc") and i.get("to"):
            inc_by[i["to"]] = inc_by.get(i["to"], 0) + i["price"] * i["inc"] // 100
    inc = sum(inc_by.values())
    out = sum(s["amount"] for s in spend)
    pool = total - fee - inc - out
    extra_sum = sum(extras.get(p["key"], 0) for p in people)
    base_budget = pool - extra_sum
    n = len(people)
    base = base_budget // n if n and base_budget > 0 else 0
    rows = []
    for p in people:
        k = p["key"]
        e, g = extras.get(k, 0), inc_by.get(k, 0)
        rows.append({"label": p["label"], "key": k, "base": base, "extra": e, "inc": g, "final": base + e + g})
    left = base_budget - base * n if n and base_budget > 0 else base_budget
    return {"total": total, "fee": fee, "inc": inc, "spend": out, "pool": pool, "extra_sum": extra_sum,
            "base_budget": base_budget, "base": base, "n": n, "left": left, "rows": rows}


def m(v):
    """메소 → '1,178만' 식 표기 (음수는 앞에 -)."""
    if not v:
        return "0"
    return ("-" if v < 0 else "") + cool.meso(abs(v))


def item_line(i, label):
    s = f"· **{i['name']}** {m(i['price'])} (수수료 {'상점 0%' if i['fee'] == 0 else str(i['fee']) + '%'}"
    if i.get("inc") and i.get("to"):
        s += f" · 인센 {i['inc']}% {label(i['to'])}"
    return s + ")"


def hints(items, people):
    out = []
    for i in items:
        if i.get("inc") and not i.get("to"):
            out.append(f"{i['name']}: 인센티브율은 골랐는데 받을 사람이 없어서 계산에서 뺐어요.")
    if not people:
        out.append("참여자를 먼저 골라 주세요.")
    return out


def summary_lines(r):
    return [f"총 판매 {m(r['total'])} · 수수료 -{m(r['fee'])} · 인센 -{m(r['inc'])} · 지출 -{m(r['spend'])}",
            f"**분배 기준 예산 {m(r['pool'])}**" + (f" · 추가·감액 합계 {m(r['extra_sum'])}" if r["extra_sum"] else ""),
            f"**기본분배 {r['n']}명 × {m(r['base'])}**" + (f" (남는 돈 {m(r['left'])})" if r["left"] > 0 and r["n"] else "")]


EXAMPLE = {
    "items": [{"name": "자쿰투구", "price": 12_000_000, "fee": 5, "inc": 0, "to": None},
              {"name": "혼목", "price": 3_000_000, "fee": 0, "inc": 0, "to": None},
              {"name": "장공10", "price": 50_000_000, "fee": 3, "inc": 5, "to": "n:홍길동"}],
    "spend": [{"name": "운반비", "amount": 1_000_000}],
    "people": [{"key": f"n:{n}", "label": n} for n in ("홍길동", "달토끼", "꼬마", "푸른곰", "바람")],
    "extras": {"n:달토끼": 500_000},
}
