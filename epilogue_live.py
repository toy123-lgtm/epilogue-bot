#!/usr/bin/env python3
"""에필로그 봇 상시 실행판 (오라클 서버에서 systemd로 24시간 실행)

- 분배 체크리스트 버튼 [철수 보냄]을 누르면 바로 체크 (글쓴이·운영진만)
- /미지급 : 누른 사람의 아직 못 받은/안 보낸 분배금 목록 (본인에게만 보임)
- 레이드 입장 쿨타임: 입장 버튼·/입장 으로 기록하면 7일 뒤 다시 입장 가능할 때 DM 알림 (/쿨타임, /입장취소, /입장버튼)
- 기존 epilogue_bot.py auto 작업을 2분마다 실행, 새 분배금 글·가입 인증 반응은 바로 처리

실행: python epilogue_live.py epilogue_config.json
환경변수: DISCORD_TOKEN, DRY_RUN=false, EPILOGUE_STATE(기록 파일 경로), ALERT_WEBHOOK, SHEET_WEBHOOK
"""
import asyncio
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


_, RAIDS = cool.conf(CFG)
RAID_CHOICES = [app_commands.Choice(name=f"{r['emoji']} {r['name']}", value=k) for k, r in RAIDS.items()]
NONE = discord.AllowedMentions.none()


async def reply(inter, fn, *args):
    """기록 파일 작업이 밀려 있어도 3초 제한에 안 걸리게 먼저 응답 예약 후 결과 전송 (나에게만 보임)."""
    await inter.response.defer(ephemeral=True, thinking=True)
    try:
        text = await work(fn, *args)
    except Exception as e:
        logging.exception("처리 실패")
        text = f"처리 중 오류가 났어요: {str(e)[:150]}"
    await inter.followup.send(text, ephemeral=True, allowed_mentions=NONE)


@tree.command(name="입장", description="레이드 입장 기록 → 7일 뒤 다시 들어갈 수 있을 때 DM 알림", guild=GUILD)
@app_commands.describe(레이드="입장한 레이드", 시각="비우면 지금. 예: 21:30, 어제 21:30, 12/8 21:30, 30분전")
@app_commands.choices(레이드=RAID_CHOICES)
async def cmd_enter(inter: discord.Interaction, 레이드: app_commands.Choice[str], 시각: str = ""):
    await reply(inter, cool.record, CFG, str(inter.user.id), 레이드.value, 시각)


@tree.command(name="쿨타임", description="내 레이드별 다음 입장 가능 시각 (나에게만 보여요)", guild=GUILD)
async def cmd_cool(inter: discord.Interaction):
    await reply(inter, cool.listing, CFG, str(inter.user.id))


@tree.command(name="입장취소", description="레이드 입장 기록과 알림 지우기", guild=GUILD)
@app_commands.choices(레이드=RAID_CHOICES)
async def cmd_cancel(inter: discord.Interaction, 레이드: app_commands.Choice[str]):
    await reply(inter, cool.cancel, CFG, str(inter.user.id), 레이드.value)


@tree.command(name="입장버튼", description="(운영진) 이 채널에 레이드 입장 기록 버튼판 올리기", guild=GUILD)
@app_commands.default_permissions(manage_guild=True)
async def cmd_panel(inter: discord.Interaction):
    def post():
        bot.api("POST", f"/channels/{inter.channel_id}/messages", cool.panel(CFG))
        return "버튼판을 올렸어요. 고정(핀)해 두면 찾기 쉬워요."
    await reply(inter, post)


async def on_cool_button(inter, cid):
    uid = str(inter.user.id)
    parts = cid.split(":")
    if parts[1] == "list":
        return await reply(inter, cool.listing, CFG, uid)
    fn = {"in": cool.record, "snooze": cool.snooze, "stop": cool.cancel}.get(parts[1])
    if fn and len(parts) == 3:
        await reply(inter, fn, CFG, uid, parts[2])


@client.event
async def on_interaction(inter: discord.Interaction):
    if inter.type != discord.InteractionType.component:
        return
    cid = (inter.data or {}).get("custom_id", "")
    if cid.startswith("cool:"):
        return await on_cool_button(inter, cid)
    if not cid.startswith("dist:"):
        return
    await inter.response.defer()  # 3초 안에 응답 (화면 갱신은 바로 뒤에)
    roles = [str(r.id) for r in getattr(inter.user, "roles", [])]
    try:
        ok, note = await work(bot.dist_toggle, CFG, str(inter.channel_id), str(inter.message.id),
                              int(cid.split(":")[1]), str(inter.user.id), roles)
    except Exception as e:
        logging.exception("버튼 처리 실패")
        ok, note = False, f"처리 중 오류가 났어요: {str(e)[:150]}"
    if note:
        await inter.followup.send(note, ephemeral=True)


@client.event
async def on_thread_create(thread: discord.Thread):
    forums = set(CFG.get("distribute", {}).get("forum_channel_ids") or CFG["forum_channel_ids"])
    if str(thread.parent_id) in forums:
        pending.add("distribute")
        wake.set()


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
