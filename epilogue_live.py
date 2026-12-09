#!/usr/bin/env python3
"""에필로그 봇 상시 실행판 (오라클 서버에서 systemd로 24시간 실행)

- 분배 체크리스트 버튼 [철수 보냄]을 누르면 바로 체크 (글쓴이·운영진만)
- /미지급 : 누른 사람의 아직 못 받은/안 보낸 분배금 목록 (본인에게만 보임)
- /기타분배: 길드대항전·네오도쿄·웨딩파퀘·기타 분배금 글을 기타-분배금 포럼에 (받을 사람 고르기 → 드랍템 입력)
- 입장 카드 [📝 분배글 만들기] → 봇이 분배금 포럼에 글을 대신 올리고 체크리스트(글쓴이 = 누른 사람)
- 입장 카드 [🎲 아이템 추첨] / /추첨 : 나누기 어려운 드랍템을 파티원(또는 고른 사람) 중 무작위로 뽑아 결과를 모두 보이게 게시
- 레이드 입장 기록: 버튼판에서 파티 단위 기록 → 재입장 가능 시각에 채널 알림(🔔 누른 사람만 멘션, DM 없음),
  자동 갱신 주간 일정표(/일정표), /쿨타임, /달력, /입장버튼
- 기존 epilogue_bot.py auto 작업을 2분마다 실행, 새 분배금 글·가입 인증 반응은 바로 처리

실행: python epilogue_live.py epilogue_config.json
환경변수: DISCORD_TOKEN, DRY_RUN=false, EPILOGUE_STATE(기록 파일 경로), ALERT_WEBHOOK, SHEET_WEBHOOK
"""
import asyncio
import io
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import discord
from discord import app_commands

import epilogue_bot as bot
import epilogue_cool as cool

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
CFG_PATH = sys.argv[1] if len(sys.argv) > 1 else "epilogue_config.json"
with open(CFG_PATH, encoding="utf-8") as f:
    CFG = json.load(f)
INTERVAL = int(CFG.get("live", {}).get("interval_sec", 120))

# 기록 파일을 읽고 쓰는 작업은 모두 이 스레드 하나에서 차례로 실행 (동시 수정 방지)
WORKER = ThreadPoolExecutor(max_workers=1)

intents = discord.Intents.none()
intents.guilds = True            # 포럼 새 글(thread_create)
intents.guild_reactions = True   # 가입-인증 반응
intents.voice_states = True      # /뽑기: 내가 들어 있는 음성 채널 사람 (특권 인텐트 아님)
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)
GUILD = discord.Object(id=int(CFG["guild_id"]))
pending = set()
wake = asyncio.Event()


async def work(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(WORKER, fn, *args)


def run_task(task):
    try:
        bot.run_task(CFG, task)
    except SystemExit:  # 토큰 오류: 알림은 이미 보냄. 프로세스를 끝내 systemd가 재시작하게 함
        logging.error("토큰 오류로 종료")
        raise
    except Exception as e:
        logging.exception("%s 실패: %s", task, e)


@tree.command(name="미지급", description="내가 아직 못 받은 / 안 보낸 분배금 목록 (나에게만 보여요)", guild=GUILD)
async def cmd_unpaid(inter: discord.Interaction):
    text = await work(bot.my_unpaid, str(inter.user.id))
    await inter.response.send_message(text, ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())


NONE = discord.AllowedMentions.none()


def roles_of(inter):
    return [str(r.id) for r in getattr(inter.user, "roles", [])]


async def reply(inter, fn, *args):
    """기록 파일 작업이 밀려 있어도 3초 제한에 안 걸리게 먼저 응답 예약 후 결과 전송 (나에게만 보임).
    어떤 경우에도 '생각 중…'으로 남지 않게: 12초 넘게 밀리면 '늦어지고 있어요' 안내(작업은 계속), 오류도 안내."""
    try:
        if not inter.response.is_done():
            await inter.response.defer(ephemeral=True, thinking=True)
    except discord.HTTPException:
        logging.exception("응답 예약 실패")
    job = asyncio.ensure_future(work(fn, *args))
    try:
        text = await asyncio.wait_for(asyncio.shield(job), SLOW_SEC)
    except asyncio.TimeoutError:
        job.add_done_callback(lambda j: j.cancelled() or (j.exception() and logging.error("늦은 작업 실패: %s", j.exception())))
        text = "다른 작업이 밀려 처리가 늦어지고 있어요. 곧 반영되니 잠시 뒤 확인해 주세요."
    except Exception as e:
        logging.exception("처리 실패")
        text = f"처리 중 오류가 났어요: {str(e)[:150]}"
    if isinstance(text, tuple):
        text = text[1]
    await safe_send(inter, text or "처리했어요.")


SLOW_SEC = 12


async def safe_send(inter, text):
    """누른 사람에게만 보이는 안내. 응답 전이면 바로, 이미 응답했으면 후속 메시지로. 실패해도 봇은 계속."""
    try:
        if inter.response.is_done():
            await inter.followup.send(text, ephemeral=True, allowed_mentions=NONE)
        else:
            await inter.response.send_message(text, ephemeral=True, allowed_mentions=NONE)
    except discord.HTTPException:
        logging.exception("안내 전송 실패")


@tree.command(name="쿨타임", description="내 레이드별 다음 입장 가능 시각 (나에게만 보여요)", guild=GUILD)
async def cmd_cool(inter: discord.Interaction):
    await reply(inter, cool.listing, CFG, str(inter.user.id))


@tree.command(name="달력", description="이번 달 내 레이드 입장 가능 일정 달력 (나에게만 보여요)", guild=GUILD)
async def cmd_month(inter: discord.Interaction):
    await send_month(inter)


async def send_month(inter):
    """/달력과 일정표의 [📆 이번 달 달력] 버튼 공용. 누른 사람이 낀 파티만, 누른 사람에게만 보임."""
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        await work(cool.view, str(inter.user.id))
        png = await work(cool.month_image, CFG, None, None, str(inter.user.id))
        await inter.followup.send(file=discord.File(io.BytesIO(png), "raid-month.png"), ephemeral=True)
    except Exception as e:
        logging.exception("달력 실패")
        await inter.followup.send(f"달력을 못 만들었어요: {str(e)[:150]}", ephemeral=True)


@tree.command(name="통계", description="(운영진) 레이드 입장 기록 기능 사용 현황 (나에게만 보여요)", guild=GUILD)
@app_commands.default_permissions(manage_guild=True)
async def cmd_stats(inter: discord.Interaction):
    await reply(inter, cool.stats_text, CFG)


@tree.command(name="입장버튼", description="(운영진) 이 채널에 레이드 입장 기록 버튼판 올리기", guild=GUILD)
@app_commands.default_permissions(manage_guild=True)
async def cmd_panel(inter: discord.Interaction):
    def post():
        bot.api("POST", f"/channels/{inter.channel_id}/messages", cool.panel(CFG))
        return "버튼판을 올렸어요. 고정(핀)해 두면 찾기 쉬워요."
    await reply(inter, post)


@tree.command(name="일정표", description="(운영진) 이 채널에 레이드 일정 보기 버튼(내 일정·달력) 올리기", guild=GUILD)
@app_commands.default_permissions(manage_guild=True)
async def cmd_board(inter: discord.Interaction):
    def post():
        msg = bot.api("POST", f"/channels/{inter.channel_id}/messages",
                      {"content": "📅 일정표 준비 중…", "allowed_mentions": {"parse": []}})
        cool.set_board(CFG, inter.channel_id, msg["id"])
        return "일정 보기 버튼을 올렸어요. 고정(핀)해 주세요. 예전 일정표 메시지는 지워도 돼요."
    await reply(inter, post)


class PickView(discord.ui.View):
    """레이드 버튼을 누른 사람에게만 보이는 '같이 입장한 사람 고르기'.
    custom_id(raid:who:키 / raid:solo:키)로 on_raid_button에서 처리 → 봇을 다시 켜거나 오래 지나도 '응답하지 않았어요'가 안 뜸."""

    def __init__(self, key):
        super().__init__(timeout=None)
        sel = discord.ui.UserSelect(placeholder="같이 입장한 사람 고르기 (나는 자동 포함)", min_values=1, max_values=24,
                                    custom_id=f"raid:who:{key}")
        btn = discord.ui.Button(label="나 혼자 기록", style=discord.ButtonStyle.secondary, row=1,
                                custom_id=f"raid:solo:{key}")
        for it in (sel, btn):
            it.callback = self.noop
            self.add_item(it)

    async def noop(self, inter):  # 실제 처리는 on_interaction → on_raid_button
        pass


async def pick_done(inter, key, ids):
    await inter.response.edit_message(content="기록 중…", view=None)
    try:
        ok, note = await work(cool.record, CFG, key, str(inter.user.id), ids, str(inter.channel_id))
    except Exception as e:
        logging.exception("입장 기록 실패")
        note = f"기록 중 오류가 났어요: {str(e)[:150]}"
    await inter.edit_original_response(content=note)


class TimeModal(discord.ui.Modal, title="입장 시각 수정"):
    at = discord.ui.TextInput(label="입장한 시각", placeholder="예: 21:30 / 어제 21:30 / 12/8 21:30 / 30분전", max_length=30)

    def __init__(self, pid):
        super().__init__()
        self.pid = pid

    async def on_submit(self, inter):
        await reply(inter, cool.set_time, CFG, self.pid, str(inter.user.id), roles_of(inter), str(self.at.value))


class PostModal(discord.ui.Modal, title="분배글"):
    """입장 카드의 [📝 분배글 만들기/고치기]. 다 비워도 되고(미정으로 올라감), 나중에 다시 눌러 고칠 수 있음.
    드랍템 판매금액에서 수수료(기본 5%, 상점 0%, 줄마다 % 지정 가능)를 빼고 파티 인원수로 나눈 1인당 금액을 자동 계산."""

    def __init__(self, pid, old, submit=None):
        super().__init__()
        self.pid = pid
        self.submit = submit  # 기타 분배용: (inter, fields)를 받는 함수. 없으면 입장 카드 분배글
        self.inputs = {}
        specs = (("drop", "드랍템 (한 줄에 하나: 이름 판매금액)", "예: 자쿰투구 1200만 / 혼목 300만 상점 / 장공10 5000만 3%", True),
                 ("guests", "외부인 (디스코드에 없는 사람, 쉼표로)", "예: 용병철수, 지나가던궁수", False),
                 ("split", "나누는 인원 (비우면 나 + 태그 + 외부인)", "직접 정하려면 숫자: 예) 6", False),
                 ("each", "1인당 분배금 (비우면 자동 계산)", "수수료 5%·상점 0%를 빼고 나누는 인원으로 나눠요", False),
                 ("memo", "메모 (사람별 금액이 다르면 여기에)", "예: 홍길동 250만, 나머지 200만", True))
        for k, label, ph, para in specs:
            ti = discord.ui.TextInput(label=label, placeholder=ph, required=False, default=old.get(k) or None,
                                      max_length=600 if para else 80,
                                      style=discord.TextStyle.paragraph if para else discord.TextStyle.short)
            self.inputs[k] = ti
            self.add_item(ti)

    async def on_submit(self, inter):
        fields = {k: str(v.value or "") for k, v in self.inputs.items()}
        if self.submit:
            await self.submit(inter, fields)
        else:
            await reply(inter, cool.make_post, CFG, self.pid, str(inter.user.id), roles_of(inter), fields)
        pending.add("distribute")  # 체크리스트 바로 달기
        wake.set()


class DrawModal(discord.ui.Modal, title="아이템 추첨"):
    """입장 카드 [🎲 아이템 추첨]과 /추첨 공용. submit(inter, 아이템, 인원)으로 처리."""
    item = discord.ui.TextInput(label="추첨할 아이템", placeholder="예: 자쿰투구, 혼목", max_length=60)
    count = discord.ui.TextInput(label="당첨 인원 (비우면 1명)", placeholder="예: 1", required=False, max_length=3)

    def __init__(self, submit):
        super().__init__()
        self.submit = submit

    async def on_submit(self, inter):
        await self.submit(inter, str(self.item.value or ""), str(self.count.value or ""))


class DrawPickView(discord.ui.View):
    """/추첨: 대상 고르기 → 아이템 입력창. custom_id(draw:who)로 처리해 봇 재시작·시간 경과에도 동작."""

    def __init__(self):
        super().__init__(timeout=None)
        sel = discord.ui.UserSelect(placeholder="추첨 대상 고르기 (나도 넣으려면 같이 골라요)", min_values=2, max_values=25,
                                    custom_id="draw:who")
        sel.callback = self.noop
        self.add_item(sel)

    async def noop(self, inter):  # 실제 처리는 on_interaction → on_draw_pick
        pass


@tree.command(name="추첨", description="나누기 어려운 아이템을 고른 사람 중 무작위로 뽑기 (결과는 이 채널에 보여요)", guild=GUILD)
async def cmd_draw(inter: discord.Interaction):
    await inter.response.send_message("추첨 대상을 골라 주세요. 고르면 아이템 입력창이 열려요.",
                                      view=DrawPickView(), ephemeral=True)


async def on_draw_pick(inter):
    data = inter.data or {}
    bots = {str(k) for k, v in (data.get("resolved") or {}).get("users", {}).items() if v.get("bot")}
    ids = [str(u) for u in data.get("values", []) if str(u) not in bots]
    ch = str(inter.channel_id)

    async def submit(minter, item, count):
        await reply(minter, cool.draw_free, CFG, ch, str(minter.user.id), ids, item, count)
    await inter.response.send_modal(DrawModal(submit))


ALLOW_USERS = discord.AllowedMentions(users=True, roles=False, everyone=False)


@tree.command(name="뽑기", description="후보 중 무작위로 당첨자 뽑기 (메시지 리액션 > 명단 > 역할 > 내 음성채널 > 서버 전체 순)", guild=GUILD)
@app_commands.describe(
    인원="뽑을 당첨자 수 (기본 1명)",
    메시지="이 메시지에 리액션 누른 사람 중에서 뽑기 (메시지 링크 또는 ID)",
    명단="후보를 직접 입력 (멘션 또는 이름을 띄어쓰기/쉼표로 구분)",
    역할="이 역할을 가진 사람 중에서 뽑기",
)
async def fetch_all_members(guild):
    """서버 멤버 전체를 REST로 가져옴 (discord.py의 fetch_members는 members 인텐트가 없으면 예외라 직접 호출).
    [{id, bot, names, roles}]. 개발자 포털에서 SERVER MEMBERS INTENT가 꺼져 있으면 Forbidden."""
    out, after = [], 0
    while True:
        page = await client.http.get_members(guild.id, 1000, after or None)
        for m in page:
            u = m["user"]
            out.append({"id": u["id"], "bot": bool(u.get("bot")), "roles": [str(r) for r in m.get("roles", [])],
                        "names": [m.get("nick"), u.get("global_name"), u.get("username")]})
        if len(page) < 1000:
            return out
        after = int(page[-1]["user"]["id"])


DRAW_TIMEOUT = 60


@tree.command(name="뽑기", description="후보 중 무작위로 당첨자 뽑기 (메시지 리액션 > 명단 > 역할 > 내 음성채널 > 서버 전체 순)", guild=GUILD)
@app_commands.describe(
    인원="뽑을 당첨자 수 (기본 1명)",
    메시지="이 메시지에 리액션 누른 사람 중에서 뽑기 (메시지 링크 또는 ID)",
    명단="후보를 직접 입력 (멘션 또는 이름을 띄어쓰기/쉼표로 구분, 봇은 자동 제외)",
    역할="이 역할을 가진 사람 중에서 뽑기",
)
async def cmd_random_draw(inter: discord.Interaction, 인원: app_commands.Range[int, 1, 50] = 1,
                          메시지: str | None = None, 명단: str | None = None, 역할: discord.Role | None = None):
    # 느린 작업(멤버 조회 등) 전에 3초 안에 응답 예약. 이후 어떤 오류·지연이든 반드시 followup으로 끝냄
    await inter.response.defer()

    async def fail(text):
        await inter.followup.send(text, ephemeral=True)

    async def run():
        guild, me = inter.guild, client.user.id
        note = ""
        if 메시지:
            mid = cool.parse_msg_id(메시지)
            if not mid:
                return None, "메시지 링크 또는 ID를 확인해주세요.", ""
            try:
                msg = await inter.channel.fetch_message(mid)
            except discord.NotFound:
                return None, "이 채널에서 해당 메시지를 찾을 수 없어요.", ""
            users = {}
            for r in msg.reactions:
                async for u in r.users():
                    if not u.bot and u.id != me:
                        users[u.id] = f"<@{u.id}>"
            return list(users.values()), None, note
        if 명단:
            pool = cool.parse_names(명단)
            try:
                members = await fetch_all_members(guild)
                pool, dropped = cool.filter_bot_names(pool, members)
                if dropped:
                    note = f" (봇 {dropped}개 제외)"
            except discord.Forbidden:
                note = " (⚠️ 멤버 목록 권한이 없어 봇 제외는 못 했어요)"
            return pool, None, note
        if 역할:
            rid = str(역할.id)
            return [f"<@{m['id']}>" for m in await fetch_all_members(guild) if not m["bot"] and rid in m["roles"]], None, note
        vs = getattr(inter.user, "voice", None)
        if vs and vs.channel:
            ids = [uid for uid in vs.channel.voice_states if uid != me and not (guild.get_member(uid) and guild.get_member(uid).bot)]
            return [f"<@{uid}>" for uid in ids], None, note
        return [f"<@{m['id']}>" for m in await fetch_all_members(guild) if not m["bot"]], None, note

    try:
        pool, err, note = await asyncio.wait_for(run(), DRAW_TIMEOUT)
    except discord.Forbidden:
        return await fail("봇이 서버 멤버 목록·메시지를 볼 권한이 없어요. 개발자 포털에서 SERVER MEMBERS INTENT를 켜거나, 메시지/명단으로 뽑아 주세요.")
    except asyncio.TimeoutError:
        return await fail("후보를 불러오는 데 너무 오래 걸렸어요. 잠시 뒤 다시 해 보거나 명단/메시지로 뽑아 주세요.")
    except Exception as e:  # discord.HTTPException 포함: '생각 중…'으로 남지 않게 항상 안내
        logging.exception("뽑기 후보 조회 실패")
        return await fail(f"후보를 불러오지 못했어요: {str(e)[:120]}")
    if err:
        return await fail(err)
    pool = list(dict.fromkeys(pool))
    if not pool:
        return await fail("후보가 없어요 😢")
    winners = cool.pick(pool, 인원)
    try:
        await inter.followup.send(f"🎉 당첨자: {', '.join(winners)} (후보 {len(pool)}명 중 {len(winners)}명){note}",
                                  allowed_mentions=ALLOW_USERS)
    except Exception:
        logging.exception("뽑기 결과 전송 실패")


EXTRA_CHOICES = [app_commands.Choice(name=f"{x['emoji']} {x['name']}", value=k) for k, x in cool.extras(CFG).items()]


class ExtraPickView(discord.ui.View):
    """/기타분배: 받을 사람 고르기 → 드랍템 입력창. custom_id(xdist:who:키)로 처리해 봇 재시작·시간 경과에도 동작."""

    def __init__(self, key):
        super().__init__(timeout=None)
        sel = discord.ui.UserSelect(placeholder="분배금 받을 사람 고르기 (나는 자동으로 빠져요)", min_values=1, max_values=25,
                                    custom_id=f"xdist:who:{key}")
        sel.callback = self.noop
        self.add_item(sel)

    async def noop(self, inter):  # 실제 처리는 on_interaction → on_extra_pick
        pass


async def on_extra_pick(inter, key):
    data = inter.data or {}
    bots = {str(k) for k, v in (data.get("resolved") or {}).get("users", {}).items() if v.get("bot")}
    ids = [str(u) for u in data.get("values", []) if str(u) not in bots]

    async def submit(minter, fields):
        await reply(minter, cool.extra_post, CFG, key, str(minter.user.id), ids, fields)
    await inter.response.send_modal(PostModal("", {}, submit))


@tree.command(name="기타분배", description="길드대항전·네오도쿄·웨딩파퀘 등 분배금 글을 기타-분배금 포럼에 올리기", guild=GUILD)
@app_commands.describe(콘텐츠="어떤 콘텐츠의 분배금인가요?")
@app_commands.choices(콘텐츠=EXTRA_CHOICES)
async def cmd_extra(inter: discord.Interaction, 콘텐츠: app_commands.Choice[str]):
    await inter.response.send_message(
        f"{콘텐츠.name} 분배금을 받을 사람을 골라 주세요. 고르면 드랍템 입력창이 열려요.",
        view=ExtraPickView(콘텐츠.value), ephemeral=True)


async def on_extra_button(inter):
    tid = str(inter.channel_id)  # 버튼은 글(스레드)의 첫 메시지에 있음

    async def submit(minter, fields):
        await reply(minter, cool.extra_edit, CFG, tid, str(minter.user.id), roles_of(minter), fields)
    await inter.response.send_modal(PostModal("", cool.extra_fields(tid), submit))


async def on_raid_button(inter, cid):
    _, act, arg = (cid.split(":") + ["", ""])[:3]
    uid, ch = str(inter.user.id), str(inter.channel_id)
    if act == "pick":
        if cool.raid(CFG, arg).get("all"):
            return await reply(inter, cool.record, CFG, arg, uid, [], ch)
        return await inter.response.send_message(
            f"{cool.label(CFG, arg)} 같이 입장한 사람을 골라 주세요. 지금 시각으로 기록되고, 카드에서 시각을 고칠 수 있어요.",
            view=PickView(arg), ephemeral=True)
    if act == "who":
        ids = [str(u) for u in (inter.data or {}).get("values", [])]
        bots = {str(k) for k, v in ((inter.data or {}).get("resolved") or {}).get("users", {}).items() if v.get("bot")}
        return await pick_done(inter, arg, [u for u in ids if u not in bots])
    if act == "solo":
        return await pick_done(inter, arg, [])
    if act == "time":
        return await inter.response.send_modal(TimeModal(arg))
    if act == "post":
        return await inter.response.send_modal(PostModal(arg, cool.post_fields(arg)))
    if act == "draw":
        async def submit(minter, item, count):
            await reply(minter, cool.draw, CFG, arg, str(minter.user.id), roles_of(minter), item, count)
        return await inter.response.send_modal(DrawModal(submit))
    if act in ("sub", "unsub"):
        return await reply(inter, cool.subscribe, CFG, arg, uid, act == "sub")
    if act == "del":
        return await reply(inter, cool.delete, CFG, arg, uid, roles_of(inter))
    if act == "again":
        return await reply(inter, cool.again, CFG, arg, uid, ch)
    if act == "cal":
        return await send_month(inter)
    if act == "week":
        return await reply(inter, cool.my_week, CFG, uid)


@client.event
async def on_interaction(inter: discord.Interaction):
    if inter.type != discord.InteractionType.component:
        return
    cid = (inter.data or {}).get("custom_id", "")
    if cid.startswith("raid:"):
        try:
            return await on_raid_button(inter, cid)
        except Exception as e:  # 어떤 오류든 누른 사람에게 짧게 알림 ('생각 중…'으로 남지 않게)
            logging.exception("레이드 버튼 처리 실패")
            return await safe_send(inter, f"처리 중 오류가 났어요: {str(e)[:150]}")
    if cid.startswith("xdist:who:"):
        return await on_extra_pick(inter, cid.split(":", 2)[2])
    if cid == "xdist:edit":
        return await on_extra_button(inter)
    if cid == "draw:who":
        return await on_draw_pick(inter)
    if not cid.startswith("dist:"):
        return
    # 기록만 바꾸고(디스코드 호출 없음) 버튼 응답으로 바로 화면을 바꾼 뒤, 태그 변경 등은 뒤에서 처리
    roles = [str(r.id) for r in getattr(inter.user, "roles", [])]
    tid, mid = str(inter.channel_id), str(inter.message.id)
    job = asyncio.ensure_future(work(bot.dist_click, CFG, tid, mid, int(cid.split(":")[1]), str(inter.user.id), roles))
    done, _ = await asyncio.wait({job}, timeout=2.0)
    if not done:  # 다른 작업이 밀려 있으면 3초 제한에 안 걸리게 먼저 응답 예약
        await inter.response.defer()
    try:
        ok, note, body = await job
    except Exception as e:
        logging.exception("버튼 처리 실패")
        ok, note, body = False, f"처리 중 오류가 났어요: {str(e)[:150]}", None
    if ok and body:
        view = raw_view(body.get("components"))
        if inter.response.is_done():
            await inter.edit_original_response(content=body["content"], view=view, allowed_mentions=NONE)
        else:
            await inter.response.edit_message(content=body["content"], view=view, allowed_mentions=NONE)
        try:
            await work(bot.dist_after, CFG, tid, mid)
        except Exception:
            logging.exception("체크리스트 후속 처리 실패")
    elif note:
        if inter.response.is_done():
            await inter.followup.send(note, ephemeral=True)
        else:
            await inter.response.send_message(note, ephemeral=True)
    elif not inter.response.is_done():
        await inter.response.defer()


def raw_view(rows):
    """체크리스트 버튼(dict)을 discord.py 화면으로. 누르면 on_interaction에서 custom_id로 처리."""
    if not rows:
        return None
    v = discord.ui.View(timeout=None)
    for r, row in enumerate(rows):
        for c in row["components"]:
            v.add_item(discord.ui.Button(style=discord.ButtonStyle(c.get("style", 2)), label=c.get("label"),
                                         custom_id=c["custom_id"], row=r))
    return v


@client.event
async def on_thread_create(thread: discord.Thread):
    forums = set(CFG.get("distribute", {}).get("forum_channel_ids") or CFG["forum_channel_ids"])
    if str(thread.parent_id) in forums:
        pending.add("distribute")
        wake.set()


@client.event
async def on_raw_thread_delete(ev: discord.RawThreadDeleteEvent):
    """파티 스레드를 직접 지우면 그 입장 기록도 지움 (안 그러면 쿨타임이 남아 새 기록이 막힘)."""
    try:
        await work(cool.thread_gone, CFG, str(ev.thread_id))
    except Exception:
        logging.exception("스레드 삭제 처리 실패")


@client.event
async def on_raw_reaction_add(ev: discord.RawReactionActionEvent):
    if str(ev.channel_id) == CFG["verify_channel_id"] and ev.user_id != client.user.id:
        pending.add("verify")
        wake.set()


async def scheduler():
    await client.wait_until_ready()
    last = 0.0
    while not client.is_closed():
        try:
            await asyncio.wait_for(wake.wait(), timeout=max(1, INTERVAL - (time.time() - last)))
            await asyncio.sleep(5)  # 원글 첨부·멘션이 다 올라올 때까지 잠깐 대기
        except asyncio.TimeoutError:
            pass
        wake.clear()
        if time.time() - last >= INTERVAL:
            pending.clear()
            last = time.time()
            tasks = ["auto"]
        else:
            tasks = sorted(pending)
            pending.clear()
        for t in tasks:
            try:
                await work(run_task, t)
            except SystemExit:
                await client.close()
                return


async def cool_loop():
    await client.wait_until_ready()
    try:  # 켜질 때 일정표를 1번 다시 그림 (버튼이 바뀌었으면 기존 메시지에 반영)
        await work(cool.refresh_board, CFG)
    except Exception:
        logging.exception("일정표 갱신 실패")
    while not client.is_closed():
        try:
            await work(cool.due, CFG)
        except Exception:
            logging.exception("쿨타임 알림 실패")
        await asyncio.sleep(60)


@client.event
async def setup_hook():
    try:
        await tree.sync(guild=GUILD)
    except discord.HTTPException as e:  # 명령 등록 권한(applications.commands)이 없어도 버튼·주기 작업은 계속
        logging.error("/미지급 등록 실패: %s", e)
    client.loop.create_task(scheduler())
    client.loop.create_task(cool_loop())


@client.event
async def on_ready():
    logging.info("접속: %s (DRY=%s)", client.user, bot.DRY)


if __name__ == "__main__":
    client.run(bot.bot_token(), log_handler=None)
