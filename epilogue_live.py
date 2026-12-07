#!/usr/bin/env python3
"""에필로그 봇 상시 실행판 (오라클 서버에서 systemd로 24시간 실행)

- 분배 체크리스트 버튼 [철수 보냄]을 누르면 바로 체크 (글쓴이·운영진만)
- /미지급 : 누른 사람의 아직 못 받은/안 보낸 분배금 목록 (본인에게만 보임)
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


@client.event
async def on_interaction(inter: discord.Interaction):
    if inter.type != discord.InteractionType.component:
        return
    cid = (inter.data or {}).get("custom_id", "")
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


@client.event
async def setup_hook():
    try:
        await tree.sync(guild=GUILD)
    except discord.HTTPException as e:  # 명령 등록 권한(applications.commands)이 없어도 버튼·주기 작업은 계속
        logging.error("/미지급 등록 실패: %s", e)
    client.loop.create_task(scheduler())


@client.event
async def on_ready():
    logging.info("접속: %s (DRY=%s)", client.user, bot.DRY)


if __name__ == "__main__":
    client.run(bot.bot_token(), log_handler=None)
