"""분배표 만들기 (시안) 화면: 디스코드 안에서 구역별로 채우는 작성 화면. 저장·분배금 포럼 연결 없음(시안).
진입: 스레드·소그룹 글의 [분배표 만들기] 버튼(tt:dist). 작성 화면은 누른 사람에게만 보이고, [분배표 올리기]는 그 스레드에 결과글만 올림."""
import asyncio
import copy

import discord

import epilogue_cool as cool
import epilogue_dist as dist

HAS_LABEL = hasattr(discord.ui, "Label")  # 입력창 안의 선택 목록은 discord.py 2.6 이상
NONE = discord.AllowedMentions.none()
BLURPLE = 0x5865F2
FETCH = None  # 서버 멤버 전체를 가져오는 함수(guild) → [{id,bot,roles,nick,global_name,username}]. epilogue_live가 채움


async def resolve(inter, text):
    """이름 칸 글자를 서버 멤버와 맞춤. 디스코드 사람 선택 메뉴는 한글 검색 때 글자가 잘려 보여서 이름 입력으로 대신함.
    ([(사람 ID, 표시 이름)], 안내할 문제 목록)"""
    if FETCH is None:
        return [], ["이 서버에서는 이름 찾기를 쓸 수 없어요."]
    members = await asyncio.wait_for(FETCH(inter.guild), 30)
    ids, problems = cool.match_names(members, text)
    by = {str(m["id"]): m for m in members}
    out = []
    for i in ids:
        m = by[i]
        out.append((i, (m.get("nick") or m.get("global_name") or m.get("username") or i).split("/")[0]))
    return out, problems


def new_state(me, name):
    p = {"key": f"u:{me}", "label": name}
    return {"items": [], "spend": [], "people": [p], "extras": {}}


def label_of(st):
    names = {p["key"]: p["label"] for p in st["people"]}

    def f(k):
        if k in names:
            return names[k]
        return f"<@{k[2:]}>" if k.startswith("u:") else k[2:]
    return f


def who(p):
    return f"<@{p['key'][2:]}>" if p["key"].startswith("u:") else p["label"]


def add_person(st, key, label):
    if all(p["key"] != key for p in st["people"]):
        st["people"].append({"key": key, "label": label})


def compose(st):
    r = dist.calc(st["items"], st["spend"], st["people"], st["extras"])
    lab = label_of(st)
    e = discord.Embed(title="분배표 작성 중 (시안)", color=BLURPLE,
                      description="위에서부터 ①②③ 순서로 채우고, 맨 아래 [분배표 올리기]를 누르면 끝나요.")
    e.add_field(name="① 아이템", inline=False, value="\n".join(dist.item_line(i, lab) for i in st["items"])
                or "아직 없어요. **[+ 아이템 추가]** 를 눌러 주세요.")
    e.add_field(name="② 지출 (분배 전에 뺌)", inline=False,
                value="\n".join(f"· {s['name']} {dist.m(s['amount'])}" for s in st["spend"]) or "없으면 건너뛰세요.")
    ex = [f"{who(p)} {'+' if st['extras'][p['key']] > 0 else ''}{dist.m(st['extras'][p['key']])}"
          for p in st["people"] if st["extras"].get(p["key"])]
    e.add_field(name=f"③ 참여자 {len(st['people'])}명", inline=False,
                value=" · ".join(who(p) for p in st["people"]) + ("\n추가·감액: " + ", ".join(ex) if ex else "")
                + "\n-# [③ 참여자 이름 추가]로 파티원 이름을 적으면 들어와요. 기본은 모두 똑같이 나눠요.")
    e.add_field(name="계산 결과", inline=False, value="\n".join(dist.summary_lines(r) + dist.hints(st["items"], st["people"])))
    return e, r


def result_embed(st, r, by):
    e = discord.Embed(title="분배표 (시안)", color=BLURPLE,
                      description=f"만든 사람 <@{by}> · 아이템 {len(st['items'])}개 · 참여자 {r['n']}명")
    lab = label_of(st)
    e.add_field(name="아이템", inline=False, value="\n".join(dist.item_line(i, lab) for i in st["items"]) or "-")
    e.add_field(name="요약", inline=False, value="\n".join(dist.summary_lines(r)))
    e.add_field(name="사람별 수령액", inline=False, value="\n".join(
        f"{who({'key': x['key'], 'label': x['label']})} **{dist.m(x['final'])}** "
        f"(기본 {dist.m(x['base'])}" + (f" + 추가 {dist.m(x['extra'])}" if x["extra"] else "")
        + (f" + 인센 {dist.m(x['inc'])}" if x["inc"] else "") + ")" for x in r["rows"]) or "-")
    e.set_footer(text="시안이라 저장·지급 체크는 아직 연결되지 않았어요.")
    return e


def parse_signed(text):
    t = (text or "").strip().replace(" ", "")
    neg = t.startswith("-")
    v = cool.money(t.lstrip("+-"))
    return None if v is None else (-v if neg else v)


class Owned(discord.ui.View):
    def __init__(self, st, owner):
        super().__init__(timeout=1800)
        self.st, self.owner = st, owner

    async def interaction_check(self, inter):
        if str(inter.user.id) != self.owner:
            await inter.response.send_message("만든 사람만 쓸 수 있는 화면이에요.", ephemeral=True)
            return False
        return True

    async def refresh(self, inter):
        e, _ = compose(self.st)
        if inter.response.is_done():  # 이름 찾느라 먼저 응답 예약한 경우
            return await inter.edit_original_response(embed=e, view=self)
        await inter.response.edit_message(embed=e, view=self)


class ItemModal(discord.ui.Modal, title="아이템 추가"):
    def __init__(self, view):
        super().__init__()
        self.v = view
        self.name = discord.ui.TextInput(label="아이템 이름", max_length=30, placeholder="예: 장공10")
        self.price = discord.ui.TextInput(label="판매 금액", max_length=20, placeholder="1200만, 1억 2000만처럼 써도 돼요")
        self.add_item(self.name)
        self.add_item(self.price)
        if HAS_LABEL:
            self.fee = discord.ui.Select(required=True, options=[
                discord.SelectOption(label=l, value=str(v), default=(v == 5)) for l, v in dist.FEES])
            self.inc = discord.ui.Select(required=False, options=[
                discord.SelectOption(label=l, value=str(v), default=(v == 0)) for l, v in dist.INCS])
            self.add_item(discord.ui.Label(text="수수료율", description="경매장 5%, 상점 판매는 0%", component=self.fee))
            self.add_item(discord.ui.Label(text="인센티브율 (판매해 준 사람 몫)", component=self.inc))
            self.to = discord.ui.TextInput(label="인센티브 받을 사람 (있을 때만)", required=False, max_length=30,
                                           placeholder="예: 웅식  (이름 일부만 써도 돼요)")
            self.add_item(self.to)
        else:
            self.fee = discord.ui.TextInput(label="수수료율 (%)", default="5", max_length=3, required=False)
            self.add_item(self.fee)

    async def on_submit(self, inter):
        price = cool.money(str(self.price.value))
        if price is None or price <= 0 or not str(self.name.value).strip():
            return await inter.response.send_message("이름과 판매 금액을 다시 확인해 주세요. (예: 1200만)", ephemeral=True)
        item = {"name": str(self.name.value).strip(), "price": price, "fee": 5, "inc": 0, "to": None}
        if HAS_LABEL:
            item["fee"] = int((self.fee.values or ["5"])[0])
            item["inc"] = int((self.inc.values or ["0"])[0])
            name = str(self.to.value or "").strip()
            if name:
                await inter.response.defer()  # 서버 멤버 조회가 3초 넘을 수 있어 먼저 응답 예약
                found, problems = await resolve(inter, name)
                if problems or len(found) != 1:
                    return await inter.followup.send("인센티브 받을 사람을 확인해 주세요.\n" + "\n".join(
                        problems or ["한 명만 적어 주세요."]), ephemeral=True)
                item["to"] = f"u:{found[0][0]}"
                add_person(self.v.st, item["to"], found[0][1])
        else:
            try:
                item["fee"] = max(0, min(100, int(str(self.fee.value or "5"))))
            except ValueError:
                pass
        self.v.st["items"].append(item)
        await self.v.refresh(inter)


class SpendModal(discord.ui.Modal, title="지출 추가"):
    def __init__(self, view):
        super().__init__()
        self.v = view
        self.name = discord.ui.TextInput(label="지출 이름", max_length=30, placeholder="예: 운반비, 파티 지원금")
        self.amount = discord.ui.TextInput(label="금액", max_length=20, placeholder="100만")
        self.add_item(self.name)
        self.add_item(self.amount)

    async def on_submit(self, inter):
        v = cool.money(str(self.amount.value))
        if v is None or v <= 0 or not str(self.name.value).strip():
            return await inter.response.send_message("이름과 금액을 다시 확인해 주세요. (예: 100만)", ephemeral=True)
        self.v.st["spend"].append({"name": str(self.name.value).strip(), "amount": v})
        await self.v.refresh(inter)


class ExtraModal(discord.ui.Modal, title="추가·감액 지정"):
    def __init__(self, view):
        super().__init__()
        self.v = view
        self.amount = discord.ui.TextInput(label="금액 (+는 더 지급, -는 감액, 0은 해제)", max_length=20, placeholder="+50만 또는 -30만")
        self.who = discord.ui.TextInput(label="누구에게? (참여자 이름)", max_length=30, placeholder="예: 웅식  (이름 일부만 써도 돼요)")
        self.add_item(self.who)
        self.add_item(self.amount)

    async def on_submit(self, inter):
        v = parse_signed(str(self.amount.value))
        if v is None:
            return await inter.response.send_message("금액을 다시 확인해 주세요. (예: +50만)", ephemeral=True)
        st = self.v.st
        name = "".join(str(self.who.value).split()).lower()
        hit = [p for p in st["people"] if name and name in "".join(p["label"].split()).lower()]
        exact = [p for p in hit if "".join(p["label"].split()).lower() == name]
        hit = exact or hit
        if len(hit) != 1:
            return await inter.response.send_message(
                "참여자에 없는 이름이에요. 먼저 [③ 참여자 이름 추가]로 넣어 주세요." if not hit else
                f"{len(hit)}명이 해당돼요 ({', '.join(p['label'] for p in hit[:5])}). 조금 더 적어 주세요.", ephemeral=True)
        key = hit[0]["key"]
        if v:
            st["extras"][key] = v
        else:
            st["extras"].pop(key, None)
        await self.v.refresh(inter)


class PeopleModal(discord.ui.Modal, title="참여자 이름 추가"):
    def __init__(self, view):
        super().__init__()
        self.v = view
        self.names = discord.ui.TextInput(label="파티원 이름 (띄어쓰기로 구분)", placeholder="예: 웅식 추링 토벤  (이름 일부만 써도 돼요)",
                                          style=discord.TextStyle.paragraph, max_length=500)
        self.add_item(self.names)

    async def on_submit(self, inter):
        await inter.response.defer()  # 서버 멤버 조회가 3초 넘을 수 있어 먼저 응답 예약
        try:
            found, problems = await resolve(inter, str(self.names.value))
        except discord.Forbidden:
            return await inter.followup.send("봇이 서버 멤버 목록을 볼 권한이 없어요. 개발자 포털에서 SERVER MEMBERS INTENT를 켜 주세요.",
                                             ephemeral=True)
        except Exception as e:
            return await inter.followup.send(f"이름을 확인하지 못했어요: {str(e)[:120]}", ephemeral=True)
        for i, label in found:
            add_person(self.v.st, f"u:{i}", label)
        await self.v.refresh(inter)
        if problems:
            await inter.followup.send("이름을 확인해 주세요. (찾은 사람은 이미 넣었어요)\n" + "\n".join(problems), ephemeral=True)


class DistView(Owned):
    def __init__(self, st, owner):
        super().__init__(st, owner)

    @discord.ui.button(label="③ 참여자 이름 추가", style=discord.ButtonStyle.primary, row=0)
    async def b_people(self, inter, _):
        await inter.response.send_modal(PeopleModal(self))

    @discord.ui.button(label="+ 아이템 추가", style=discord.ButtonStyle.primary, row=1)
    async def b_item(self, inter, _):
        await inter.response.send_modal(ItemModal(self))

    @discord.ui.button(label="+ 지출 추가", style=discord.ButtonStyle.secondary, row=1)
    async def b_spend(self, inter, _):
        await inter.response.send_modal(SpendModal(self))

    @discord.ui.button(label="추가·감액 지정", style=discord.ButtonStyle.secondary, row=1)
    async def b_extra(self, inter, _):
        await inter.response.send_modal(ExtraModal(self))

    @discord.ui.button(label="예시로 채우기", style=discord.ButtonStyle.secondary, row=2)
    async def b_example(self, inter, _):
        self.st.update(copy.deepcopy(dist.EXAMPLE))
        await self.refresh(inter)

    @discord.ui.button(label="초기화", style=discord.ButtonStyle.secondary, row=2)
    async def b_reset(self, inter, _):
        keep = self.st["people"][:1]
        self.st.update({"items": [], "spend": [], "people": keep, "extras": {}})
        await self.refresh(inter)

    @discord.ui.button(label="분배표 올리기", style=discord.ButtonStyle.success, row=2)
    async def b_post(self, inter, _):
        st = self.st
        if not st["items"] or not st["people"]:
            return await inter.response.send_message("아이템과 참여자를 먼저 넣어 주세요.", ephemeral=True)
        r = dist.calc(st["items"], st["spend"], st["people"], st["extras"])
        await inter.channel.send(embed=result_embed(st, r, str(inter.user.id)), view=PostedView(st, r), allowed_mentions=NONE)
        await inter.response.edit_message(content="스레드에 올렸어요. (시안)", embed=None, view=None)


class PostedView(discord.ui.View):
    """올라간 분배글의 지급 버튼 자리 (시안: 눌러도 기록하지 않음)."""

    def __init__(self, st, r):
        super().__init__(timeout=None)
        for x in r["rows"][:20]:
            b = discord.ui.Button(label=f"{x['label'][:20]} 보냄", style=discord.ButtonStyle.secondary)
            b.callback = self.dummy
            self.add_item(b)

    async def dummy(self, inter):
        await inter.response.send_message("시안이라 지급 체크는 아직 연결되지 않았어요. 실제 기능에서는 여기서 ✅ 체크돼요.", ephemeral=True)


async def start(inter):
    if not isinstance(inter.channel, discord.Thread):
        return await inter.response.send_message("스레드 안에서 써 주세요.", ephemeral=True)
    st = new_state(inter.user.id, getattr(inter.user, "display_name", str(inter.user.id)))
    e, _ = compose(st)
    await inter.response.send_message(embed=e, view=DistView(st, str(inter.user.id)), ephemeral=True, allowed_mentions=NONE)
