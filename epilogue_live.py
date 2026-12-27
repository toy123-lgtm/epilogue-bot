#!/usr/bin/env python3
"""에필로그 봇 상시 실행판 (오라클 서버에서 systemd로 24시간 실행)

- 분배 체크리스트 버튼 [철수 보냄]을 누르면 바로 체크 (글쓴이·운영진만)
- /미지급 : 누른 사람의 아직 못 받은/안 보낸 분배금 목록 (본인에게만 보임)
- /기타분배: 길드대항전·네오도쿄·웨딩파퀘·기타 분배금 글을 기타-분배금 포럼에 (받을 사람 고르기 → 드랍템 입력)
- 입장 카드 [📝 분배글 만들기] → 봇이 분배금 포럼에 글을 대신 올리고 체크리스트(글쓴이 = 누른 사람)
- /추첨 (입장 카드의 [🎲] 버튼은 빠짐, 옛 카드에 남은 버튼은 그대로 동작) : 나누기 어려운 드랍템을 파티원(또는 고른 사람) 중 무작위로 뽑아 결과를 모두 보이게 게시
- 레이드 입장 기록: 버튼판에서 파티 단위 기록 → 재입장 가능 시각에 채널 알림(🔔 누른 사람만 멘션, DM 없음),
  자동 갱신 주간 일정표(/일정표), /달력, /입장버튼
- 소그룹-대화 새 글마다 봇이 [이 멤버로 입장 기록]·[이 멤버로 기타 분배글] 버튼을 자동으로 달고, 글에 태그된 사람·댓글 단 사람을 후보로 미리 채움.
  입장 기록 화면의 [🔊 음성채널 사람 불러오기]는 접속자를 후보로 채우고 구경꾼은 빼서 확정 (음성 상태 인텐트 사용)
- 🔒비공개 대화 채널에 고정된 [🔒 비공개 그룹방 만들기](반영 때 1번 올리고, 있으면 재사용. config group.private_panel=false면 끔)
- 입장 기록 선택 화면의 [🔒 비공개 대화 만들기]: 포럼 글 없이 고른 사람(음성채널 접속자 미리 채움)으로 바로 비공개 대화. 대화 안 [🗓️ 입장 기록]은 대화 멤버를 후보로 채움
- 소그룹 글의 [🔒 이 멤버로 비공개 대화]: 후보를 group.private_channel_id(없으면 panel_parent_ids 첫 채널) 비공개 스레드에 알림 없이 초대 + 멘션 1번
- 소그룹 글(·config thread_tools.panel_parent_ids 아래 비공개 스레드)에 [📣 멤버 전체 태그]·[➕ 멤버 추가]·[➖ 멤버 제외] 버튼:
  그 스레드 멤버만 멘션(스레드 밖·길드 전체 알림 없음), 기본은 스레드 멤버만 누를 수 있음(thread_tools.who=anyone이면 누구나)
- 대나무숲(익명 글쓰기, 3% 확률 실명 공개, 검수·신고·작성자 조회): epilogue_confess.py, /대나무숲·/대숲패널\n- 기존 epilogue_bot.py auto 작업을 2분마다 실행, 새 분배금 글·가입 인증 반응은 바로 처리

실행: python epilogue_live.py epilogue_config.json
환경변수: DISCORD_TOKEN, DRY_RUN=false, EPILOGUE_STATE(기록 파일 경로), ALERT_WEBHOOK, SHEET_WEBHOOK
"""
import asyncio
import io
import json
import logging
import itertools
import queue
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

import discord
from discord import app_commands

import epilogue_bot as bot
import epilogue_confess as confess
import epilogue_cool as cool
import epilogue_dist_ui as dist_ui
import epilogue_usage as usage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
CFG_PATH = sys.argv[1] if len(sys.argv) > 1 else "epilogue_config.json"
with open(CFG_PATH, encoding="utf-8") as f:
    CFG = json.load(f)
INTERVAL = int(CFG.get("live", {}).get("interval_sec", 120))


class PriorityWorker:
    """기록 파일을 읽고 쓰는 작업은 모두 이 스레드 하나에서 차례로 실행 (동시 수정 방지).
    단, 사람이 누른 버튼·명령(우선 0)은 줄 서 있는 주기 작업(우선 1)보다 먼저 처리.
    (예전엔 2분마다 도는 auto가 길어지면 버튼이 그 뒤에 줄 서서 반응이 느렸음)"""

    def __init__(self):
        self.q = queue.PriorityQueue()
        self.seq = itertools.count()
        threading.Thread(target=self._run, name="state-worker", daemon=True).start()

    def submit(self, prio, fn, *args):
        fut = Future()
        self.q.put((prio, next(self.seq), time.time(), fn, args, fut))
        return fut

    def _run(self):
        while True:
            prio, _, t0, fn, args, fut = self.q.get()
            if not fut.set_running_or_notify_cancel():
                continue
            wait = time.time() - t0
            if prio == 0 and wait >= 2:
                logging.warning("버튼 작업 대기 %.1f초 (%s)", wait, getattr(fn, "__name__", fn))
            try:
                fut.set_result(fn(*args))
            except BaseException as e:  # SystemExit(토큰 오류)도 기다리는 쪽으로 넘김
                fut.set_exception(e)


WORKER = PriorityWorker()
# 대나무숲 전용 스레드: 주기 작업(auto)이 오래 걸려도 대나무숲 글·답글이 줄 서지 않게 따로 둠 (기록 파일도 별도)
CONFESS_WORKER = ThreadPoolExecutor(max_workers=2)

intents = discord.Intents.none()
intents.guilds = True            # 포럼 새 글(thread_create)
intents.guild_reactions = True   # 가입-인증 반응
intents.guild_messages = True    # 가입-인증 새 글 알림용 (글 내용은 안 읽음 → 개발자 포털 설정 불필요)
intents.voice_states = True      # 음성채널 접속자 후보 (비특권 인텐트, 개발자 포털 설정 불필요)
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)
GUILD = discord.Object(id=int(CFG["guild_id"]))
pending = set()
wake = asyncio.Event()


async def work(fn, *args):
    """사람이 누른 버튼·명령용 (먼저 처리)."""
    return await asyncio.wrap_future(WORKER.submit(0, fn, *args))


async def bg(fn, *args):
    """주기 작업용 (버튼 작업이 줄 서 있으면 그 뒤에)."""
    return await asyncio.wrap_future(WORKER.submit(1, fn, *args))


async def cwork(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(CONFESS_WORKER, fn, *args)


def run_task(task, parts=None):
    c0, w0, t0 = bot.API_STATS["calls"], bot.API_STATS["wait"], time.time()
    try:
        bot.run_task(CFG, task, parts=parts)
    except SystemExit:  # 토큰 오류: 알림은 이미 보냄. 프로세스를 끝내 systemd가 재시작하게 함
        logging.error("토큰 오류로 종료")
        raise
    except Exception as e:
        logging.exception("%s 실패: %s", task, e)
    finally:  # 단계별 소요 시간 (느려질 때 journalctl -u epilogue-bot 로 확인)
        took = time.time() - t0
        (logging.warning if took >= 20 else logging.info)(
            "작업 %s%s: %.1f초 · API %d회 · 요청 제한 대기 %.1f초", task, f"({parts[0]})" if parts else "", took,
            bot.API_STATS["calls"] - c0, bot.API_STATS["wait"] - w0)


@tree.command(name="미지급", description="내가 아직 못 받은 / 안 보낸 분배금 목록 (나에게만 보여요)", guild=GUILD)
async def cmd_unpaid(inter: discord.Interaction):
    await reply(inter, bot.my_unpaid, str(inter.user.id))  # 먼저 응답 예약 → 작업이 밀려도 3초 제한에 안 걸림


NONE = discord.AllowedMentions.none()


def roles_of(inter):
    return [str(r.id) for r in getattr(inter.user, "roles", [])]


async def reply(inter, fn, *args, runner=None):
    """기록 파일 작업이 밀려 있어도 3초 제한에 안 걸리게 먼저 응답 예약 후 결과 전송 (나에게만 보임).
    어떤 경우에도 '생각 중…'으로 남지 않게: 12초 넘게 밀리면 '늦어지고 있어요' 안내(작업은 계속), 오류도 안내."""
    try:
        if not inter.response.is_done():
            await inter.response.defer(ephemeral=True, thinking=True)
    except discord.HTTPException:
        logging.exception("응답 예약 실패")
    job = asyncio.ensure_future((runner or work)(fn, *args))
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
    if text == confess.QUIET:  # 확인 메시지 없이 '생각 중…' 응답만 지움
        try:
            await inter.delete_original_response()
        except discord.HTTPException:
            logging.exception("응답 삭제 실패")
        return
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


OWNER_ONLY = "이 명령은 토이만 쓸 수 있어요."


def owner_run(fn):
    """로그·통계 성격 명령: 명령 목록에서는 관리자에게만 보이게 하고(default_permissions), 실행은 owner_user_ids만 허용."""
    async def run(inter, *a):
        if not usage.is_owner(CFG, inter.user.id):
            return await safe_send(inter, OWNER_ONLY)
        return await fn(inter, *a)
    return run


@tree.command(name="사용기록", description="(토이 전용) 명령어·버튼 사용 기록: 누가 뭘 썼고 뭐가 안 쓰이는지 (나에게만 보여요)", guild=GUILD)
@app_commands.default_permissions(administrator=True)
@app_commands.describe(보기="요약(기본) / 미사용 / 사람별 / 분배표(누가 누구 몫 버튼을 눌렀는지)", 일수="최근 며칠 (기본 14)")
@app_commands.choices(보기=[app_commands.Choice(name=n, value=n) for n in ("요약", "미사용", "사람별", "분배표")])
async def cmd_usage(inter: discord.Interaction, 보기: app_commands.Choice[str] | None = None,
                    일수: app_commands.Range[int, 1, 60] = 14):
    async def go(i):
        await reply(i, usage.report, CFG, 보기.value if 보기 else "요약", 일수)
    await owner_run(go)(inter)


@tree.command(name="입장버튼", description="(토이 전용) 이 채널에 레이드 입장 기록 버튼판 올리기", guild=GUILD)
@app_commands.default_permissions(administrator=True)
async def cmd_panel(inter: discord.Interaction):
    if not usage.is_owner(CFG, inter.user.id):
        return await safe_send(inter, OWNER_ONLY)
    def post():
        bot.api("POST", f"/channels/{inter.channel_id}/messages", cool.panel(CFG))
        return "버튼판을 올렸어요. 고정(핀)해 두면 찾기 쉬워요."
    await reply(inter, post)


@tree.command(name="일정표", description="(토이 전용) 이 채널에 레이드 일정 보기 버튼(내 일정·달력) 올리기", guild=GUILD)
@app_commands.default_permissions(administrator=True)
async def cmd_board(inter: discord.Interaction):
    if not usage.is_owner(CFG, inter.user.id):
        return await safe_send(inter, OWNER_ONLY)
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
        sel = discord.ui.UserSelect(placeholder="같이 입장한 사람 고르기", min_values=1, max_values=24,
                                    custom_id=f"raid:who:{key}")
        btn = discord.ui.Button(label="나 혼자 기록", style=discord.ButtonStyle.secondary, row=1,
                                custom_id=f"raid:solo:{key}")
        vc = discord.ui.Button(label="음성채널 사람 불러오기", emoji="🔊", style=discord.ButtonStyle.primary, row=1,
                               custom_id=f"raid:voice:{key}")
        items = [sel, vc, btn]
        if cool.private_channel(CFG):  # 기록 대신(또는 전에) 고른 사람끼리 비공개 대화부터
            items.append(discord.ui.Button(label="비공개 대화 만들기", emoji="🔒", style=discord.ButtonStyle.secondary,
                                           row=1, custom_id=f"raid:pv:{key}"))
        for it in items:
            it.callback = self.noop
            self.add_item(it)

    async def noop(self, inter):  # 실제 처리는 on_interaction → on_raid_button
        pass


# ---------- 후보를 미리 채워 두고 확인만 하는 화면 (소그룹 글 버튼·음성 접속자) ----------
# 사람 목록은 메모리에만 보관 (1시간). 봇이 재시작되면 '만료' 안내가 나가고 버튼을 다시 누르면 돼요.
PICKS = {}


def new_pick(uid, ids, mode, raid=None):
    now = time.time()
    for k in [k for k, v in PICKS.items() if now - v["ts"] > 3600]:
        PICKS.pop(k)
    token = format(int.from_bytes(__import__("os").urandom(4), "big"), "x")
    PICKS[token] = {"by": str(uid), "ids": [str(i) for i in ids], "mode": mode, "raid": raid, "ts": now}
    return token


def pick_view(token):
    """미리 채운 사람 고르기(빼고 더하기) + 한 번에 확정하는 버튼. 레이드를 이미 골랐으면 [✅ 이대로 기록] 하나, 아니면 레이드 버튼들."""
    st = PICKS[token]
    v = discord.ui.View(timeout=None)
    defaults = [discord.Object(id=int(u)) for u in st["ids"][:24]]
    v.add_item(discord.ui.UserSelect(placeholder="빼거나 더할 사람 고르기", min_values=0, max_values=24,
                                     default_values=defaults, custom_id=f"gp:sel:{token}"))
    if st["mode"] == "pv":
        v.add_item(discord.ui.Button(label="이 멤버로 비공개 대화", emoji="🔒", style=discord.ButtonStyle.success, row=1,
                                     custom_id=f"gp:pv:{token}"))
        v.add_item(discord.ui.Button(label="이름으로 적기", emoji="✏️", style=discord.ButtonStyle.secondary, row=1,
                                     custom_id=f"gp:pvn:{token}"))
    elif st["mode"] == "rec" and st["raid"]:
        v.add_item(discord.ui.Button(label="이대로 기록", emoji="✅", style=discord.ButtonStyle.success, row=1,
                                     custom_id=f"gp:go:{token}:{st['raid']}"))
        if cool.private_channel(CFG):
            v.add_item(discord.ui.Button(label="이 멤버로 비공개 대화", emoji="🔒", style=discord.ButtonStyle.secondary,
                                         row=1, custom_id=f"gp:pv:{token}"))
    elif st["mode"] == "rec":
        for k, r in cool.active(CFG).items():
            v.add_item(discord.ui.Button(label=r["name"], emoji=r["emoji"] or None, style=discord.ButtonStyle.primary, row=1,
                                         custom_id=f"gp:go:{token}:{k}"))
    else:
        for i, (k, x) in enumerate(cool.extras(CFG).items()):  # 한 줄에 5개까지 → 자주 쓰는 레이드가 위 줄, 기타가 아래 줄
            v.add_item(discord.ui.Button(label=x["name"], emoji=x["emoji"] or None, row=1 + i // 5,
                                         style=discord.ButtonStyle.primary if x.get("raid") else discord.ButtonStyle.secondary,
                                         custom_id=f"gp:xd:{token}:{k}"))
    return v


def pick_text(token, head):
    ids = PICKS[token]["ids"]
    who = " ".join(f"<@{u}>" for u in ids) if ids else "(후보가 없어요. 아래에서 골라 주세요)"
    return f"{head}\n후보 {len(ids)}명: {who}\n-# 나는 자동 포함이에요. 빠질 사람은 아래에서 빼고, 맞으면 바로 버튼을 눌러 주세요."


def voice_candidates(inter, strict=False):
    """누른 사람이 있는 음성채널 접속자(봇·본인 제외). 안 들어가 있으면 사람이 2명 이상인 음성채널이 딱 하나일 때 그곳. (채널 이름, [id])."""
    uid = inter.user.id
    chans = [c for c in (inter.guild.voice_channels if inter.guild else [])]
    mine = next((c for c in chans if uid in c.voice_states), None)
    if not mine and not strict:  # strict(비공개 대화): 내가 들어가 있는 채널만 — 남의 음성채널 사람을 초대하지 않게
        busy = [c for c in chans if len(c.voice_states) >= 2]
        mine = busy[0] if len(busy) == 1 else None
    if not mine:
        return None, []
    return mine.name, [str(m) for m in mine.voice_states if m != uid]


async def drop_bots(guild, ids):
    """음악봇 등 봇 제외. 캐시에 없으면 사용자 정보를 조회해 확인(조회 실패 시 사람으로 간주)."""
    async def human(i):
        m = guild.get_member(int(i)) or client.get_user(int(i))
        if m is None:
            try:
                m = await client.fetch_user(int(i))
            except discord.HTTPException:
                return True
        return not m.bot
    flags = await asyncio.gather(*(human(i) for i in ids))
    return [i for i, ok in zip(ids, flags) if ok]


class AddView(discord.ui.View):
    """카드 [➕ 인원 추가]: 나중에 넣을 사람 고르기. custom_id(raid:addwho:pid / raid:addname:pid)로 처리 → 재시작 뒤에도 동작."""

    def __init__(self, pid):
        super().__init__(timeout=None)
        sel = discord.ui.UserSelect(placeholder="추가할 사람 고르기", min_values=1, max_values=24, custom_id=f"raid:addwho:{pid}")
        btn = discord.ui.Button(label="이름으로 추가", style=discord.ButtonStyle.secondary, row=1, custom_id=f"raid:addname:{pid}")
        for it in (sel, btn):
            it.callback = self.noop
            self.add_item(it)

    async def noop(self, inter):
        pass


class AddNameModal(discord.ui.Modal, title="이름으로 인원 추가"):
    names = discord.ui.TextInput(label="추가할 이름 (띄어쓰기로 구분)", placeholder="예: 웅식 추링  (이름 일부만 써도 돼요)",
                                 style=discord.TextStyle.paragraph, max_length=500)

    def __init__(self, pid):
        super().__init__()
        self.pid = pid

    async def on_submit(self, inter):
        await inter.response.defer(ephemeral=True, thinking=True)
        try:
            ids, problems = cool.match_names(await asyncio.wait_for(fetch_all_members(inter.guild), 30), str(self.names.value))
        except discord.Forbidden:
            return await safe_send(inter, "봇이 서버 멤버 목록을 볼 권한이 없어요. 개발자 포털에서 SERVER MEMBERS INTENT를 켜 주세요.")
        except Exception as e:
            logging.exception("인원 추가 이름 조회 실패")
            return await safe_send(inter, f"이름을 확인하지 못했어요: {str(e)[:120]}")
        if problems:
            return await safe_send(inter, "이름을 확인해 주세요.\n" + "\n".join(problems))
        await reply(inter, cool.add_members, CFG, self.pid, str(inter.user.id), roles_of(inter), ids)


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
    """/추첨에서 대상·역할을 안 적었을 때: 사람 고르기 → 바로 추첨. 아이템·인원은 이 화면이 들고 있음(10분)."""

    def __init__(self, item, count):
        super().__init__(timeout=600)
        self.item, self.count = item, count
        self.sel = discord.ui.UserSelect(placeholder="대상 고르기", min_values=2, max_values=25)
        self.sel.callback = self.done
        self.add_item(self.sel)

    async def done(self, inter):
        ids = [str(u.id) for u in self.sel.values if not u.bot]
        ch = str(inter.channel_id)
        if not self.item:  # 아이템을 안 적고 쓴 경우: 예전처럼 대상을 고르면 아이템·인원 입력창
            async def submit(minter, item, count):
                await reply(minter, cool.draw_free, CFG, ch, str(minter.user.id), ids, item, count)
            return await inter.response.send_modal(DrawModal(submit))
        await reply(inter, cool.draw_free, CFG, ch, str(inter.user.id), ids, self.item, str(self.count))


class DrawFormModal(discord.ui.Modal, title="아이템 추첨"):
    """/추첨 팝업: 아이템·인원·대상 이름. 대상은 글자 칸으로 받음(디스코드 사람 검색창은 한글 마지막 글자가 겹쳐서 뺌)."""
    item = discord.ui.TextInput(label="추첨할 아이템", placeholder="예: 자쿰투구, 혼목", max_length=60)
    count = discord.ui.TextInput(label="당첨 인원 (비우면 1명)", placeholder="예: 1", required=False, max_length=3)
    names = discord.ui.TextInput(label="대상 이름 (띄어쓰기로 구분)", placeholder="예: 웅식 추링 토벤  (이름 일부만 써도 돼요)",
                                 style=discord.TextStyle.paragraph, max_length=500)

    def __init__(self, item=None, count=None):
        super().__init__()
        if item:
            self.item.default = item[:60]
        if count and count != 1:
            self.count.default = str(count)

    async def on_submit(self, inter):
        await inter.response.defer(ephemeral=True, thinking=True)  # 멤버 조회 전에 3초 제한 피하기
        try:
            ids, problems = cool.match_names(await asyncio.wait_for(fetch_all_members(inter.guild), 30), str(self.names.value))
        except discord.Forbidden:
            return await safe_send(inter, "봇이 서버 멤버 목록을 볼 권한이 없어요. 개발자 포털에서 SERVER MEMBERS INTENT를 켜 주세요.")
        except Exception as e:
            logging.exception("추첨 이름 조회 실패")
            return await safe_send(inter, f"이름을 확인하지 못했어요: {str(e)[:120]}")
        if problems:
            return await safe_send(inter, "이름을 확인해 주세요.\n" + "\n".join(problems))
        await reply(inter, cool.draw_free, CFG, str(inter.channel_id), str(inter.user.id), ids,
                    str(self.item.value or ""), str(self.count.value or ""))


async def fetch_all_members(guild):
    """서버 멤버 전체를 REST로 가져옴 (인텐트 없이도 discord.py 검사에 안 걸리게 직접 호출). 역할 추첨·이름 칸용.
    [{id, bot, roles, nick, global_name, username}]. 개발자 포털 SERVER MEMBERS INTENT가 꺼져 있으면 Forbidden."""
    out, after = [], 0
    while True:
        page = await client.http.get_members(guild.id, 1000, after or None)
        for m in page:
            u = m["user"]
            out.append({"id": u["id"], "bot": bool(u.get("bot")), "roles": [str(r) for r in m.get("roles", [])],
                        "nick": m.get("nick"), "global_name": u.get("global_name"), "username": u.get("username")})
        if len(page) < 1000:
            return out
        after = int(page[-1]["user"]["id"])


dist_ui.FETCH = fetch_all_members  # 분배표 화면의 이름 찾기


@tree.command(name="추첨", description="나누기 어려운 아이템을 고른 사람 중 무작위로 뽑기 (결과는 이 채널에 보여요)", guild=GUILD)
@app_commands.describe(아이템="비우면 대상을 고른 뒤 입력창에서 적어요 (예: 자쿰투구)", 인원="당첨 인원 (기본 1명)",
                       역할="비우면 사람 선택 메뉴가 떠요. 역할을 고르면 그 역할 전체 중에서 바로 뽑아요 (예: 길드원)")
async def cmd_draw(inter: discord.Interaction, 아이템: str | None = None, 인원: app_commands.Range[int, 1, 50] = 1,
                   역할: discord.Role | None = None):
    if not 역할:  # 팝업 하나로: 아이템·인원·대상 이름 (사람 선택 메뉴는 한글 검색 시 글자가 잘려서 안 씀)
        return await inter.response.send_modal(DrawFormModal(아이템, 인원))
    if not 아이템:
        return await inter.response.send_message("역할로 뽑을 땐 아이템 칸에 추첨할 아이템을 적어 주세요.", ephemeral=True)
    await inter.response.defer(ephemeral=True, thinking=True)  # 멤버 조회가 느려도 3초 제한에 안 걸리게 먼저 응답
    try:
        rid = str(역할.id)
        members = await asyncio.wait_for(fetch_all_members(inter.guild), 30)
        ids = [str(m["id"]) for m in members if not m["bot"] and rid in m["roles"]]
    except discord.Forbidden:
        return await safe_send(inter, "봇이 서버 멤버 목록을 볼 권한이 없어요. 개발자 포털에서 SERVER MEMBERS INTENT를 켜 주세요.")
    except Exception as e:
        logging.exception("추첨 역할 조회 실패")
        return await safe_send(inter, f"대상을 불러오지 못했어요: {str(e)[:120]}")
    await reply(inter, cool.draw_free, CFG, str(inter.channel_id), str(inter.user.id), ids, 아이템, str(인원))


EXTRA_CHOICES = [app_commands.Choice(name=f"{x['emoji']} {x['name']}", value=k) for k, x in cool.extras(CFG).items()]


class ExtraPickView(discord.ui.View):
    """/기타분배: 받을 사람 고르기 → 드랍템 입력창. custom_id(xdist:who:키)로 처리해 봇 재시작·시간 경과에도 동작."""

    def __init__(self, key):
        super().__init__(timeout=None)
        sel = discord.ui.UserSelect(placeholder="받을 사람 고르기", min_values=1, max_values=25,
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
        await reply(minter, cool.extra_post, CFG, key, str(minter.user.id), ids, fields)  # /기타분배는 원본 글 없음
    await inter.response.send_modal(PostModal("", {}, submit))


async def on_extra_button(inter):
    tid = str(inter.channel_id)  # 버튼은 글(스레드)의 첫 메시지에 있음

    async def submit(minter, fields):
        await reply(minter, cool.extra_edit, CFG, tid, str(minter.user.id), roles_of(minter), fields)
    await inter.response.send_modal(PostModal("", cool.extra_fields(tid), submit))


async def pv_start(inter, raid=None, edit=False):
    """비공개 대화 사람 고르기 화면: 내가 음성채널에 있으면 같이 있는 사람을 후보로, 아니면 빈 목록에서 고르기.
    봇 확인(사용자 조회)이 3초를 넘길 수 있어 먼저 응답을 미뤄 둠."""
    if edit:
        await inter.response.defer()
    else:
        await inter.response.defer(ephemeral=True, thinking=True)
    name, ids = voice_candidates(inter, strict=True)
    ids = await drop_bots(inter.guild, ids) if ids else []
    token = new_pick(str(inter.user.id), ids, "pv", raid)
    head = (f"🔒 **{name}**에 있는 사람으로 비공개 대화를 만들까요? 구경만 하러 온 사람은 빼 주세요." if ids
            else "🔒 **같이 대화할 사람을 골라 주세요.** 한글 검색이 잘리면 [✏️ 이름으로 적기]를 눌러 주세요.")
    if edit:
        return await inter.edit_original_response(content=pick_text(token, head), view=pick_view(token),
                                                  allowed_mentions=NONE)
    return await inter.followup.send(pick_text(token, head), view=pick_view(token), ephemeral=True,
                                     allowed_mentions=NONE)


async def pv_create(inter, st, ids):
    """고른 사람으로 비공개 대화 만들기 (이미 응답한 상호작용의 원래 메시지를 결과로 바꿈)."""
    uid = str(inter.user.id)
    raid = st.get("raid")
    name = f"{cool.raid(CFG, raid)['name']} · {inter.user.display_name}" if raid in cool.active(CFG) \
        else inter.user.display_name
    try:
        note = await work(cool.pick_private, CFG, uid, ids, str(client.user.id), name)
    except Exception as e:
        logging.exception("비공개 대화 만들기 실패")
        note = f"비공개 대화를 만들지 못했어요: {str(e)[:150]}"
    return note


class PvNamesModal(discord.ui.Modal, title="이름으로 적기"):
    """비공개 대화 고르기 화면의 [✏️ 이름으로 적기]: 위에서 고른 사람 + 적은 이름으로 바로 만듦 (한글 검색 잘림 대신)."""
    names = discord.ui.TextInput(label="같이 대화할 이름 (띄어쓰기로 구분)", placeholder="예: 웅식 추링  (이름 일부만 써도 돼요)",
                                 style=discord.TextStyle.paragraph, max_length=500)

    def __init__(self, token):
        super().__init__()
        self.token = token

    async def on_submit(self, inter):
        st = PICKS.get(self.token)
        if not st:
            return await inter.response.send_message("이 화면은 만료됐어요. 버튼을 다시 눌러 주세요.", ephemeral=True)
        await inter.response.defer(ephemeral=True, thinking=True)
        try:
            members = await asyncio.wait_for(fetch_all_members(inter.guild), 30)
            found, problems = cool.match_names(members, str(self.names.value))
        except discord.Forbidden:
            return await inter.followup.send("봇이 서버 멤버 목록을 볼 권한이 없어요. 위 목록에서 골라 주세요.", ephemeral=True)
        except Exception as e:
            logging.exception("비공개 대화 이름 조회 실패")
            return await inter.followup.send(f"이름을 확인하지 못했어요: {str(e)[:120]}", ephemeral=True)
        if problems:  # 화면은 그대로 두고 다시 적게 함
            return await inter.followup.send("이름을 확인해 주세요.\n" + "\n".join(problems), ephemeral=True)
        ids = list(dict.fromkeys(st["ids"] + [str(u) for u in found]))
        if not [u for u in ids if u != str(inter.user.id)]:
            return await inter.followup.send("같이 대화할 사람을 한 명 이상 적어 주세요.", ephemeral=True)
        if PICKS.pop(self.token, None) is None:  # 그 사이 다른 버튼으로 이미 만들었으면 또 만들지 않음
            return await inter.followup.send("이미 처리된 화면이에요.", ephemeral=True)
        note = await pv_create(inter, st, ids)
        await inter.followup.send(note, ephemeral=True, allowed_mentions=NONE)


async def on_raid_button(inter, cid):
    _, act, arg = (cid.split(":") + ["", ""])[:3]
    uid, ch = str(inter.user.id), str(inter.channel_id)
    if act == "pick":
        if cool.raid(CFG, arg).get("all"):
            return await reply(inter, cool.record, CFG, arg, uid, [], ch)
        return await inter.response.send_message(
            f"{cool.label(CFG, arg)} 같이 입장한 사람을 골라 주세요. (나는 자동 포함) 지금 시각으로 기록되고, 카드에서 시각을 고칠 수 있어요.",
            view=PickView(arg), ephemeral=True)
    if act == "who":
        ids = [str(u) for u in (inter.data or {}).get("values", [])]
        bots = {str(k) for k, v in ((inter.data or {}).get("resolved") or {}).get("users", {}).items() if v.get("bot")}
        return await pick_done(inter, arg, [u for u in ids if u not in bots])
    if act == "solo":
        return await pick_done(inter, arg, [])
    if act == "voice":
        name, ids = voice_candidates(inter)
        ids = await drop_bots(inter.guild, ids) if ids else []
        if not name or not ids:
            return await inter.response.send_message(
                "음성채널에서 같이 있는 사람을 못 찾았어요. 음성채널에 들어가 있거나, 위에서 직접 골라 주세요.", ephemeral=True)
        token = new_pick(uid, ids, "rec", arg)
        return await inter.response.edit_message(
            content=pick_text(token, f"🔊 **{name}**에 있는 사람을 불러왔어요. 구경만 하러 온 사람은 빼 주세요."), view=pick_view(token))
    if act == "pv":  # 기록 화면 → 비공개 대화
        return await pv_start(inter, arg, edit=True)
    if act == "mem":  # 카드 [👥 인원 관리]: 추가·빼기 중 고르기
        return await inter.response.send_message("누구를 바꿀까요?", ephemeral=True, view=MemberChoiceView(arg))
    if act == "add":
        return await inter.response.send_message("파티에 추가할 사람을 골라 주세요. 스레드에 초대되고 카드·다시 입장 가능 시각에 반영돼요.",
                                                 view=AddView(arg), ephemeral=True)
    if act == "addwho":
        res = ((inter.data or {}).get("resolved") or {}).get("users", {})
        ids = [str(u) for u in (inter.data or {}).get("values", []) if not res.get(str(u), {}).get("bot")]
        await inter.response.edit_message(content="추가 중…", view=None)
        text = await work(cool.add_members, CFG, arg, uid, roles_of(inter), ids)
        return await inter.edit_original_response(content=text)
    if act == "addname":
        return await inter.response.send_modal(AddNameModal(arg))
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


async def on_group_button(inter, cid):
    """소그룹-대화 글의 [이 멤버로 …] 버튼(grp:)과 미리 채운 확인 화면(gp:)."""
    parts = cid.split(":")
    uid = str(inter.user.id)
    if cid == "grp:pv":  # 후보를 🔒 비공개 대화 채널의 비공개 스레드에 바로 초대 (확인 화면 없음)
        await inter.response.defer(ephemeral=True, thinking=True)
        note = await work(cool.group_private, CFG, str(inter.channel_id), uid, str(client.user.id))
        return await inter.followup.send(note, ephemeral=True, allowed_mentions=NONE)
    if parts[0] == "grp":
        await inter.response.defer(ephemeral=True, thinking=True)
        ids = [u for u in await work(cool.group_members, CFG, str(inter.channel_id)) if u != uid]
        mode = "rec" if parts[1] == "rec" else "xd"
        token = new_pick(uid, ids, mode)
        head = ("🗓️ **어느 레이드에 입장했나요?**" if mode == "rec" else "💰 **어떤 분배금인가요?**")
        return await inter.followup.send(pick_text(token, head), view=pick_view(token), ephemeral=True, allowed_mentions=NONE)
    _, act, token = parts[:3]
    st = PICKS.get(token)
    if not st or st["by"] != uid:
        return await inter.response.send_message(
            "이 화면은 만료됐어요. 버튼을 다시 눌러 주세요." if not st else "만든 사람만 쓸 수 있는 화면이에요.", ephemeral=True)
    if act == "sel":
        res = ((inter.data or {}).get("resolved") or {}).get("users", {})
        st["ids"] = [str(u) for u in (inter.data or {}).get("values", []) if not res.get(str(u), {}).get("bot")]
        return await inter.response.defer()
    if act == "pvn":  # 이름으로 적기 (입력창은 바로 열려 3초 제한에 안 걸림)
        return await inter.response.send_modal(PvNamesModal(token))
    if act == "pv":  # 한 번만: 토큰을 먼저 지워 두 번 눌러도 대화가 두 개 생기지 않음
        if not [u for u in st["ids"] if u != uid]:
            return await inter.response.send_message("같이 대화할 사람을 위에서 한 명 이상 골라 주세요.", ephemeral=True)
        PICKS.pop(token, None)
        await inter.response.edit_message(content="비공개 대화 만드는 중…", view=None)
        note = await pv_create(inter, st, st["ids"])
        return await inter.edit_original_response(content=note, allowed_mentions=NONE)
    key = parts[3]
    if act == "go":
        await inter.response.edit_message(content="기록 중…", view=None)
        ch = str(inter.channel_id)  # 파티 스레드는 이 채널 아래에 만들어짐
        rec = str(CFG.get("group", {}).get("record_channel_id") or "")
        src = None
        parent = str(getattr(inter.channel, "parent_id", "") or "")
        rooms = (cool.tt_conf(CFG)["parent_ids"] | {cool.private_channel(CFG) or ""}) - {""}
        # 비공개 대화방: 카드를 이 방에 (방 하나로 합침). 파티 스레드는 제외 (파티-공지 아래 스레드라 부모만 보면 헷갈림)
        room_parent = parent if parent in rooms and not await work(cool._party_of, str(inter.channel_id)) else None
        if not room_parent and rec and parent in cool.group_forums(CFG):
            ch = rec  # 포럼 글 안에서는 스레드를 또 만들 수 없어서 파티-공지 채널에 기록
            src = str(inter.channel_id)  # 분배가 끝나면 이 글도 같이 보관
        try:
            ok, note = await work(lambda: cool.record(CFG, key, uid, st["ids"], ch, src=src, room_parent=room_parent))
        except Exception as e:
            logging.exception("입장 기록 실패")
            note = f"기록 중 오류가 났어요: {str(e)[:150]}"
        PICKS.pop(token, None)
        return await inter.edit_original_response(content=note)
    if act == "xd":
        ids = list(st["ids"])
        src = (str(inter.channel_id)
               if str(getattr(inter.channel, "parent_id", "")) in cool.group_forums(CFG) else None)

        async def submit(minter, fields):
            await reply(minter, cool.extra_post, CFG, key, str(minter.user.id), ids, fields)
            PICKS.pop(token, None)
        return await inter.response.send_modal(PostModal("", {}, submit))


class HorntailConfirmModal(discord.ui.Modal):
    """혼테일 확정 명단: 투표자 중 길드원(또는 지난 확정 명단)을 미리 채우고, 고쳐서 확정."""

    def __init__(self, date, title, names):
        super().__init__(title=title[:45])
        self.date = date
        self.names = discord.ui.TextInput(label="한 줄에 한 명 (시트 이름 그대로, 손님·용병 빼고)",
                                          style=discord.TextStyle.paragraph, default=names[:1000] or None,
                                          required=True, max_length=1000)
        self.add_item(self.names)

    async def on_submit(self, inter):
        await inter.response.defer(ephemeral=True, thinking=True)
        try:
            note = await work(bot.hc_confirm, CFG, self.date, str(inter.user.id), roles_of(inter),
                              str(self.names.value), str(inter.channel_id))
        except Exception as e:
            logging.exception("혼테일 확정 실패")
            note = f"확정 중 오류가 났어요: {str(e)[:150]}"
        await inter.followup.send(note, ephemeral=True, allowed_mentions=NONE)


class ThreadNamesModal(discord.ui.Modal):
    """스레드 [➕ 멤버 추가]·[➖ 멤버 제외]: 이름을 적어 처리 (제외는 이 스레드 멤버 중에서만 찾음)."""

    def __init__(self, add):
        super().__init__(title="멤버 추가" if add else "멤버 제외")
        self.add = add
        self.names = discord.ui.TextInput(label="추가할 이름 (띄어쓰기로 구분)" if add else "뺄 이름 (띄어쓰기로 구분)",
                                          placeholder="예: 웅식 추링  (이름 일부만 써도 돼요)",
                                          style=discord.TextStyle.paragraph, max_length=500)
        self.add_item(self.names)

    async def on_submit(self, inter):
        await inter.response.defer(ephemeral=True, thinking=True)
        tid, uid, me = str(inter.channel_id), str(inter.user.id), str(client.user.id)
        try:
            members = await asyncio.wait_for(fetch_all_members(inter.guild), 30)
            if not self.add:
                # 파티 스레드는 입장 기록의 파티원 기준 (스레드를 나간 사람도 기록에서 뺄 수 있게)
                inside = set(await work(cool.party_member_ids, tid) or await work(cool.thread_member_ids, CFG, tid, me))
                members = [m for m in members if str(m["id"]) in inside]
            ids, problems = cool.match_names(members, str(self.names.value))
        except discord.Forbidden:
            return await safe_send(inter, "봇이 서버 멤버 목록을 볼 권한이 없어요. 개발자 포털에서 SERVER MEMBERS INTENT를 켜 주세요.")
        except Exception as e:
            logging.exception("스레드 멤버 이름 조회 실패")
            return await safe_send(inter, f"이름을 확인하지 못했어요: {str(e)[:120]}")
        if problems:
            return await safe_send(inter, "이름을 확인해 주세요.\n" + "\n".join(problems))
        if self.add:
            await reply(inter, cool.tt_add_members, CFG, tid, uid, ids, me)
        else:
            await reply(inter, cool.tt_remove_members, CFG, tid, uid, ids, me, roles_of(inter))


class RoomNameModal(discord.ui.Modal, title="방 이름 바꾸기"):
    name = discord.ui.TextInput(label="새 이름", placeholder="예: 토요일 자쿰 파티", max_length=90)

    async def on_submit(self, inter):
        await reply(inter, cool.rename_room, CFG, str(inter.channel_id), str(inter.user.id), roles_of(inter),
                    str(self.name.value), str(client.user.id))


async def on_thread_tool(inter, cid):
    """[📣 멤버 전체 태그]·[➕ 멤버 추가] (tt:). 대상 스레드 = 버튼이 달린 채널. 권한은 config thread_tools.who (기본 스레드 멤버만)."""
    uid, tid, me = str(inter.user.id), str(inter.channel_id), str(client.user.id)
    if cid == "tt:dist":
        return await dist_ui.start(inter)
    if cid == "tt:name":  # [✏️ 이름 바꾸기]: 입력창은 바로 열고, 권한은 제출 때 확인
        return await inter.response.send_modal(RoomNameModal())
    if cid == "tt:close":  # [📁 닫기]: 접기만 (다시 쓰면 열림)
        await inter.response.defer(ephemeral=True, thinking=True)
        mid = None
        if inter.message and any(getattr(c, "custom_id", "") in ("tt:keep", "tt:again") for r in inter.message.components
                                 for c in getattr(r, "children", [])):
            mid = str(inter.message.id)  # '닫을까요?' 글에서 눌렀으면 그 글도 같이 지움
        note = await work(cool.close_room, CFG, tid, uid, roles_of(inter), me, mid)
        return await inter.followup.send(note, ephemeral=True)
    if cid == "tt:again":  # 일주일 지난 스레드의 [✅ 이 멤버로 입장 기록]
        await inter.response.defer(ephemeral=True, thinking=True)
        ok, note, _ = await work(cool.party_redo, CFG, tid, uid, me)
        if ok:
            try:
                await inter.message.delete()
            except discord.HTTPException:
                pass
        return await inter.followup.send(note, ephemeral=True, allowed_mentions=NONE)
    if cid == "tt:redo":  # 카드의 [🔁 이 멤버로 다시 입장하기]: 지금 파티원 그대로 새 기록(쿨타임 중이면 안내만)
        await inter.response.defer(ephemeral=True, thinking=True)
        ok, note, inplace = await work(cool.party_redo, CFG, tid, uid, me)
        if ok and not inplace:  # 기록이 정리돼 새 카드를 올렸으면 예전 카드(고정 포함)는 지움
            try:
                await inter.message.delete()
            except discord.HTTPException:
                pass
        return await inter.followup.send(note, ephemeral=True, allowed_mentions=NONE)
    if cid == "tt:keep":  # 닫자는 글의 [계속 쓰기]
        await inter.response.defer(ephemeral=True, thinking=True)
        await work(cool.ask_keep, CFG, tid)
        try:
            await inter.message.delete()
        except discord.HTTPException:
            pass
        return await inter.followup.send("계속 쓸게요. 기록이 남아 있으면 일주일 뒤에 다시 물어볼게요.", ephemeral=True)
    if cid == "tt:drop":  # [🗑️ 방 삭제]: 권한 확인 후 한 번 더 묻기
        await inter.response.defer(ephemeral=True, thinking=True)
        ok, why = await work(cool.drop_check, CFG, tid, uid, roles_of(inter), me)
        if not ok:
            return await inter.followup.send(why, ephemeral=True)
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Button(label="정말 삭제", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="tt:dropok"))
        return await inter.followup.send("이 방과 대화 내용이 모두 사라져요. 이 방에서 한 입장 기록도 같이 지워져요. 되돌릴 수 없어요. 지울까요?", view=v, ephemeral=True)
    if cid == "tt:dropok":
        await inter.response.edit_message(content="지우는 중…", view=None)
        note = await work(cool.drop_room, CFG, tid, uid, roles_of(inter), me)
        try:
            await inter.edit_original_response(content=note)
        except discord.HTTPException:
            pass  # 방이 지워져 안내를 못 바꾸는 건 정상
        return
    if cid == "tt:rec":  # 비공개 대화 [🗓️ 입장 기록]: 이 대화 멤버를 후보로 채운 기록 화면
        await inter.response.defer(ephemeral=True, thinking=True)
        ids = [u for u in await work(cool.thread_member_ids, CFG, tid, me) if u != uid][:24]  # 선택 메뉴에 보이는 만큼만
        token = new_pick(uid, ids, "rec")
        return await inter.followup.send(pick_text(token, "🗓️ **어느 레이드에 입장했나요?**"), view=pick_view(token),
                                         ephemeral=True, allowed_mentions=NONE)
    if cid in ("tt:tag", cool.STICKY_ID):  # 고정 버튼 메시지·카드·맨 아래 📣 줄
        await inter.response.defer(ephemeral=True, thinking=True)
        return await inter.followup.send(await work(cool.tag_all, CFG, tid, uid, me), ephemeral=True, allowed_mentions=NONE)
    if cid in ("tt:add", "tt:del"):
        # 사람 선택 메뉴는 한글 검색 때 글자가 잘려 보여서 이름 입력창으로. 입력창은 바로 열려 3초 제한에도 안 걸림
        return await inter.response.send_modal(ThreadNamesModal(cid == "tt:add"))
    if cid in ("tt:sel", "tt:rm"):
        res = ((inter.data or {}).get("resolved") or {}).get("users", {})
        ids = [str(u) for u in (inter.data or {}).get("values", []) if not res.get(str(u), {}).get("bot")]
        await inter.response.edit_message(content="처리 중…", view=None)
        fn = cool.tt_add_members if cid == "tt:sel" else cool.tt_remove_members
        note = await work(fn, CFG, tid, uid, ids, me)
        return await inter.edit_original_response(content=note, allowed_mentions=NONE)


class ConfessModal(discord.ui.Modal):
    """대나무숲 입력창. 실명 공개 확률을 입력창 제목·안내에 항상 보여줌."""

    def __init__(self, parent=None):
        pct = confess.conf(CFG)["reveal_pct"]
        self.parent = parent
        super().__init__(title=("답글 #%s (익명)" % parent) if parent else "대나무숲 (익명)")
        self.body = discord.ui.TextInput(
            label="내용 (%d%% 확률로 실명 공개)" % pct, style=discord.TextStyle.paragraph,
            placeholder="운영진은 작성자를 확인할 수 있어요.",
            max_length=confess.conf(CFG)["max_len"])
        self.add_item(self.body)

    async def on_submit(self, inter):
        await reply(inter, confess.submit, CFG, str(inter.user.id), str(self.body.value), self.parent, runner=cwork)


@tree.command(name="대나무숲", description="대나무숲에 글 쓰기 (기본 익명, 일정 확률로 작성자 공개)", guild=GUILD)
async def cmd_confess(inter: discord.Interaction):
    if not confess.active(CFG):
        return await safe_send(inter, "대나무숲이 아직 켜져 있지 않아요.")
    await inter.response.send_modal(ConfessModal())


@tree.command(name="대숲패널", description="(운영진) 이 채널에 대나무숲 안내와 글쓰기 버튼 올리기", guild=GUILD)
@app_commands.default_permissions(manage_guild=True)
async def cmd_confess_panel(inter: discord.Interaction):
    def post():
        bot.api("POST", f"/channels/{inter.channel_id}/messages", confess.panel(CFG))
        return "안내 글과 버튼을 올렸어요. 고정(핀)해 주세요."
    await reply(inter, post)


@tree.context_menu(name="대나무숲 신고", guild=GUILD)
async def ctx_confess_report(inter: discord.Interaction, message: discord.Message):
    await reply(inter, confess.report_msg, CFG, str(message.id), str(inter.user.id), runner=cwork)


@tree.command(name="대숲잠금", description="(토이 전용) 대나무숲 채널의 일반 채팅·스레드 만들기 막기 (봇만 글 올림)", guild=GUILD)
@app_commands.default_permissions(administrator=True)
async def cmd_confess_lock(inter: discord.Interaction):
    if not usage.is_owner(CFG, inter.user.id):
        return await safe_send(inter, OWNER_ONLY)
    await reply(inter, confess.lock_channel, CFG, str(inter.user.id), roles_of(inter), runner=cwork)


@tree.command(name="대숲확인", description="(토이 전용) 대나무숲 글 작성자 조회 (조회 기록이 로그 채널에 남아요)", guild=GUILD)
@app_commands.default_permissions(administrator=True)
async def cmd_confess_lookup(inter: discord.Interaction, 번호: int):
    if not usage.is_owner(CFG, inter.user.id):
        return await safe_send(inter, OWNER_ONLY)
    await reply(inter, confess.lookup, CFG, 번호, str(inter.user.id), roles_of(inter), runner=cwork)


@tree.command(name="대숲숨김", description="(토이 전용) 대나무숲 글·답글을 번호로 숨김 처리 (내용만 가리고 기록은 남아요)", guild=GUILD)
@app_commands.default_permissions(administrator=True)
async def cmd_confess_hide(inter: discord.Interaction, 번호: int):
    if not usage.is_owner(CFG, inter.user.id):
        return await safe_send(inter, OWNER_ONLY)
    await reply(inter, confess.hide, CFG, 번호, str(inter.user.id), roles_of(inter), runner=cwork)


@tree.command(name="대숲차단", description="(토이 전용) 대나무숲 이용 제한 / 해제", guild=GUILD)
@app_commands.default_permissions(administrator=True)
async def cmd_confess_block(inter: discord.Interaction, 대상: discord.Member, 해제: bool = False):
    if not usage.is_owner(CFG, inter.user.id):
        return await safe_send(inter, OWNER_ONLY)
    await reply(inter, confess.set_block, CFG, str(대상.id), 해제, str(inter.user.id), roles_of(inter), runner=cwork)


async def on_confess_button(inter, cid):
    _, act, *rest = cid.split(":")
    if act == "write":
        if not confess.active(CFG):
            return await safe_send(inter, "대나무숲이 아직 켜져 있지 않아요.")
        return await inter.response.send_modal(ConfessModal())
    n, uid, roles = int(rest[0]), str(inter.user.id), roles_of(inter)
    if act == "reply":
        return await inter.response.send_modal(ConfessModal(parent=n))
    if act == "rep":
        return await reply(inter, confess.report, CFG, n, uid, runner=cwork)
    if act == "del":
        return await reply(inter, confess.hide, CFG, n, uid, roles, runner=cwork)
    if act in ("ok", "no"):
        try:
            await inter.response.defer(ephemeral=True)
            note, banner = await cwork(confess.review, CFG, n, act == "ok", uid, roles)
            if banner:  # 검수 메시지에서 버튼을 없애고 결과 표시
                await inter.message.edit(content=banner, view=None, allowed_mentions=NONE)
            await inter.followup.send(note, ephemeral=True, allowed_mentions=NONE)
        except Exception as e:
            logging.exception("대나무숲 검수 실패")
            await safe_send(inter, f"처리 중 오류가 났어요: {str(e)[:150]}")


def log_usage(inter):
    """모든 슬래시 명령·버튼 클릭을 사용 기록에 남김 (뒤에서 처리, 실패해도 무시). 분배표 지급 버튼은 dist_click에서 누구 몫인지까지 남김."""
    try:
        if inter.type == discord.InteractionType.application_command:
            key = "cmd:" + str((inter.data or {}).get("name", ""))
        elif inter.type == discord.InteractionType.component:
            key = usage.key_of((inter.data or {}).get("custom_id", ""))
            if key == "dist":
                return
        else:
            return
        lag = max(0, int((discord.utils.utcnow() - inter.created_at).total_seconds() * 1000))  # 누른 뒤 봇이 받기까지(ms)
        asyncio.get_running_loop().run_in_executor(CONFESS_WORKER, lambda: usage.add(key, str(inter.user.id), lag=lag))
    except Exception:
        logging.exception("사용 기록 실패")


class MemberChoiceView(discord.ui.View):
    """[👥 인원 관리] 뒤에 나오는 나만 보이는 선택: [➕ 추가]는 기존 인원 추가, [➖ 빼기]는 기존 인원 빼기 입력창."""
    def __init__(self, pid):
        super().__init__(timeout=300)
        self.add_item(discord.ui.Button(label="인원 추가", emoji="➕", style=discord.ButtonStyle.secondary, custom_id=f"raid:add:{pid}"))
        self.add_item(discord.ui.Button(label="인원 빼기", emoji="➖", style=discord.ButtonStyle.secondary, custom_id="tt:del"))


@client.event
async def on_interaction(inter: discord.Interaction):
    log_usage(inter)
    if inter.type != discord.InteractionType.component:
        return
    cid = (inter.data or {}).get("custom_id", "")
    if cid.startswith("raid:"):
        try:
            return await on_raid_button(inter, cid)
        except Exception as e:  # 어떤 오류든 누른 사람에게 짧게 알림 ('생각 중…'으로 남지 않게)
            logging.exception("레이드 버튼 처리 실패")
            return await safe_send(inter, f"처리 중 오류가 났어요: {str(e)[:150]}")
    if cid.startswith(("grp:", "gp:")):
        try:
            return await on_group_button(inter, cid)
        except Exception as e:
            logging.exception("소그룹 버튼 처리 실패")
            return await safe_send(inter, f"처리 중 오류가 났어요: {str(e)[:150]}")
    if cid == cool.PV_NEW:  # 비공개 대화 채널에 고정된 [🔒 비공개 그룹방 만들기]
        try:
            return await pv_start(inter)
        except Exception as e:
            logging.exception("비공개 그룹방 버튼 처리 실패")
            return await safe_send(inter, f"처리 중 오류가 났어요: {str(e)[:150]}")
    if cid.startswith("hc:ok:"):  # 혼테일 출발 알림의 [✅ 이 멤버로 확정]
        if not set(CFG.get("staff_role_ids") or []) & set(roles_of(inter)):
            return await inter.response.send_message("운영진만 확정할 수 있어요.", ephemeral=True)
        title, names = bot.hc_prefill(cid[len("hc:ok:"):])
        if not title:
            return await inter.response.send_message("지난 일정이라 확정할 수 없어요.", ephemeral=True)
        return await inter.response.send_modal(HorntailConfirmModal(cid[len("hc:ok:"):], title, names))
    if cid.startswith("tt:"):
        try:
            return await on_thread_tool(inter, cid)
        except Exception as e:
            logging.exception("스레드 버튼 처리 실패")
            return await safe_send(inter, f"처리 중 오류가 났어요: {str(e)[:150]}")
    if cid == "dr:next":  # 추첨 결과 글의 [🎲 아이템 추첨하기]: /추첨과 같은 입력창
        try:
            return await inter.response.send_modal(DrawFormModal())
        except Exception as e:
            logging.exception("추첨 버튼 처리 실패")
            return await safe_send(inter, f"처리 중 오류가 났어요: {str(e)[:150]}")
    if cid.startswith("cf:"):
        try:
            return await on_confess_button(inter, cid)
        except Exception:
            logging.exception("대나무숲 버튼 처리 실패")
            return await safe_send(inter, "처리 중 오류가 났어요.")
    if cid.startswith("xdist:who:"):
        return await on_extra_pick(inter, cid.split(":", 2)[2])
    if cid == "xdist:edit":
        return await on_extra_button(inter)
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
    if str(thread.parent_id) in cool.group_forums(CFG):  # 소그룹-대화 새 글: 입장 기록·분배글 버튼 자동으로 달기
        await asyncio.sleep(2)  # 첫 글이 다 올라올 때까지 잠깐 대기
        await work(cool.group_intro, CFG, str(thread.id))
        return
    if (thread.type == discord.ChannelType.private_thread and thread.owner_id != client.user.id
            and str(thread.parent_id) in cool.tt_conf(CFG)["parent_ids"]):  # 사람이 만든 비공개 스레드: 멤버 태그·추가 버튼
        await asyncio.sleep(2)
        await work(cool.tt_post_panel, CFG, str(thread.id))
        return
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


STICKY_QUIET_SEC = 20  # 마지막 메시지 뒤 이만큼 조용하면 📣 줄을 다시 올림 (대화 중엔 안 끼어듦)
sticky_count = {}
sticky_task = {}


async def sticky_later(tid):
    try:
        await asyncio.sleep(STICKY_QUIET_SEC)
    except asyncio.CancelledError:
        return
    sticky_task.pop(tid, None)
    sticky_count[tid] = 0
    try:
        await bg(cool.sticky_repost, CFG, tid, str(client.user.id))
    except Exception:
        logging.exception("📣 다시 올리기 실패")


def sticky_note(msg):
    """파티 스레드·비공개 대화에 사람 메시지가 쌓이면 조용해진 뒤 📣 줄을 맨 아래로."""
    ch = msg.channel
    n = cool.sticky_after(CFG)
    if not n or msg.author.bot or not isinstance(ch, discord.Thread) or str(ch.parent_id) not in cool.sticky_parents(CFG):
        return
    tid = str(ch.id)
    sticky_count[tid] = sticky_count.get(tid, 0) + 1
    if sticky_count[tid] < n:
        return
    if tid in sticky_task:
        sticky_task[tid].cancel()
    sticky_task[tid] = asyncio.ensure_future(sticky_later(tid))


@client.event
async def on_message(msg: discord.Message):
    """가입-인증 채널에 새 글이 오면 바로 안내 이모지(✅🎫⚔️)를 달러 verify 실행."""
    if str(msg.channel.id) == CFG["verify_channel_id"] and not msg.author.bot:
        pending.add("verify")
        wake.set()
    sticky_note(msg)


@client.event
async def on_raw_reaction_add(ev: discord.RawReactionActionEvent):
    if str(ev.channel_id) == CFG["verify_channel_id"] and ev.user_id != client.user.id:
        pending.add("verify")
        wake.set()


VERIFY_SWEEP_SEC = 3600
verify_swept = 0.0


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
            last = time.time()
            # auto를 단계별로 나눠 넣음: 단계 사이사이 버튼 작업이 끼어들 수 있게.
            # 가입 인증(verify)은 새 글·반응이 생겼을 때만 하고, 놓친 게 없게 1시간에 한 번 전체 확인
            global verify_swept
            sweep = time.time() - verify_swept >= VERIFY_SWEEP_SEC
            if sweep:
                verify_swept = time.time()
                pending.add("verify")
            jobs = [("auto", [p]) for p in bot.AUTO_PARTS if p != "verify"]
            jobs += [(t, None) for t in sorted(pending)]
            pending.clear()
        else:
            jobs = [(t, None) for t in sorted(pending)]
            pending.clear()
        for t, parts in jobs:
            try:
                await bg(run_task, t, parts)
            except SystemExit:
                await client.close()
                return


async def cool_loop():
    await client.wait_until_ready()
    try:  # 켜질 때 일정표를 1번 다시 그림 (버튼이 바뀌었으면 기존 메시지에 반영)
        await bg(cool.refresh_board, CFG)
    except Exception:
        logging.exception("일정표 갱신 실패")
    while not client.is_closed():
        try:
            await bg(cool.due, CFG)
        except Exception:
            logging.exception("쿨타임 알림 실패")
        await asyncio.sleep(60)


async def confess_cleanup():
    await client.wait_until_ready()
    try:  # 켜질 때 한 번: 이미 올라간 대숲 글의 옛 버튼 정리
        n = await cwork(confess.refresh_buttons, CFG)
        if n:
            logging.info("대나무숲 옛 글 버튼 정리: %d개", n)
    except Exception:
        logging.exception("대나무숲 버튼 정리 실패")


@client.event
async def setup_hook():
    try:
        await tree.sync(guild=GUILD)
    except discord.HTTPException as e:  # 명령 등록 권한(applications.commands)이 없어도 버튼·주기 작업은 계속
        logging.error("/미지급 등록 실패: %s", e)
    client.loop.create_task(scheduler())
    client.loop.create_task(cool_loop())
    client.loop.create_task(confess_cleanup())


@client.event
async def on_ready():
    logging.info("접속: %s (DRY=%s)", client.user, bot.DRY)
    global PANELS_DONE
    if not PANELS_DONE:  # 반영 때 1번: 기존 비공개 대화의 버튼 줄을 새 버튼으로
        PANELS_DONE = True
        await bg(cool.tt_refresh_panels, CFG, str(client.user.id))
        try:
            await bg(cool.pv_ensure_panel, CFG, str(client.user.id))
        except Exception:
            logging.exception("비공개 그룹방 안내 확인 실패")
        try:  # 이미 올라간 파티 카드에도 새 버튼(📣·📁), 버전이 바뀐 뒤 처음 켤 때 1번
            await bg(cool.refresh_cards, CFG)
        except Exception:
            logging.exception("파티 카드 버튼 갱신 실패")
        try:  # 열린 파티 스레드·비공개 대화 맨 아래에 📣 줄 (이미 맨 아래면 그대로)
            await bg(cool.sticky_all, CFG, str(client.user.id))
        except Exception:
            logging.exception("📣 줄 올리기 실패")  # 비공개 대화 채널의 [🔒 비공개 그룹방 만들기] (있으면 재사용)


PANELS_DONE = False


if __name__ == "__main__":
    client.run(bot.bot_token(), log_handler=None)