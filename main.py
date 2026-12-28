import asyncio
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys

import aioconsole
import asyncpg
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from bot_utils import BASE_DIR, owner_only
from detection_settings import DetectionSettings
from web_ui import Dashboard
from rule_settings import RuleSettings
from cogs.counter import NWORDS_WEIGHTS
from cogs.responses import DEFAULT_RESPONSES

logger = logging.getLogger(__name__)


class BotCommandTree(app_commands.CommandTree):
    async def on_error(self, interaction, error):
        if isinstance(error, app_commands.CheckFailure):
            message = str(error) or "你沒有使用這個指令的權限。"
        else:
            logger.error("Slash command failed", exc_info=(type(error), error, error.__traceback__))
            message = "指令執行失敗，詳細錯誤已記錄。"
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


@app_commands.command(name="sync", description="【擁有者】全域同步所有斜線指令")
@owner_only()
async def sync_slash(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    synced = await interaction.client.tree.sync()
    await interaction.followup.send(f"成功全域同步 {len(synced)} 個斜線指令！", ephemeral=True)


@app_commands.command(name="reload", description="【擁有者】重新載入所有 Cog 模組")
@owner_only()
async def reload_slash(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    results = await interaction.client.reload_all_cogs()
    await interaction.followup.send(format_reload(results), ephemeral=True)


@app_commands.command(name="restart", description="【擁有者】完整重新啟動機器人程序")
@owner_only()
async def restart_slash(interaction: discord.Interaction):
    if interaction.client.restart_requested:
        await interaction.response.send_message('機器人已在重新啟動。', ephemeral=True)
        return
    await interaction.response.send_message('機器人即將完整重新啟動。', ephemeral=True)
    interaction.client.request_restart()


@commands.command(name='restart')
@commands.is_owner()
async def restart_text(ctx):
    if ctx.bot.restart_requested:
        await ctx.send('機器人已在重新啟動。')
        return
    await ctx.send('機器人即將完整重新啟動。')
    ctx.bot.request_restart()


def format_reload(results):
    failed = [name for name, success in results.items() if not success]
    return "所有模組已成功重新載入！" if not failed else "以下模組重載失敗，請查看日誌：" + "、".join(failed)


class MyBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.voice_states = True
        super().__init__(command_prefix="!", intents=intents, tree_cls=BotCommandTree)
        self.db = None
        self.detection_settings = DetectionSettings()
        self.keyword_rules = None
        self.response_rules = None
        self.terminal_task = None
        self.database_task = None
        self.dashboard = None
        self.reload_lock = asyncio.Lock()
        self.shutting_down = False
        self.restart_requested = False
        self.tree.add_command(sync_slash)
        self.tree.add_command(reload_slash)
        self.tree.add_command(restart_slash)
        self.add_command(restart_text)

    def request_restart(self):
        if self.restart_requested or self.shutting_down:
            return False
        self.restart_requested = True
        asyncio.create_task(self._restart_soon(), name='bot-restart')
        return True

    async def _restart_soon(self):
        # Give Discord and the local HTTP handler time to send their responses.
        await asyncio.sleep(1)
        logger.info('開始完整重啟機器人')
        await self.close()

    def cog_names(self):
        return [f'cogs.{path.stem}' for path in sorted((BASE_DIR / 'cogs').glob('*.py'))
                if not path.name.startswith('__')]

    async def connect_database(self):
        pool = None
        try:
            pool = await asyncio.wait_for(asyncpg.create_pool(
                user=os.getenv('DB_USER', 'postgres'), password=os.getenv('DB_PASSWORD'),
                database=os.getenv('DB_NAME', 'postgres'), host=os.getenv('DB_HOST', '127.0.0.1'),
                port=int(os.getenv('DB_PORT', '5432')), min_size=1, max_size=5,
                command_timeout=10,
            ), timeout=10)
            # Read-only validation: database creation/migrations are explicit.
            await pool.fetch('SELECT user_id, count FROM nword_stats LIMIT 0')
            self.db = pool
            logger.info('資料庫連線成功')
        except Exception:
            logger.exception('資料庫不可用；計數暫停，60 秒後重試。新資料庫請先執行 schema.sql。')
            if pool is not None:
                pool.terminate()

    async def database_reconnect(self):
        while not self.shutting_down:
            await asyncio.sleep(60)
            if self.db is None:
                await self.connect_database()

    async def setup_hook(self):
        self.keyword_rules = RuleSettings('keyword', NWORDS_WEIGHTS)
        self.response_rules = RuleSettings('response', DEFAULT_RESPONSES,
                                           legacy_path=BASE_DIR / 'auto_responses.json')
        await self.connect_database()
        for name in self.cog_names():
            try:
                await self.load_extension(name)
                logger.info('已載入模組：%s', name)
            except Exception:
                logger.exception('載入模組失敗：%s', name)
        self.database_task = asyncio.create_task(self.database_reconnect(), name='database-reconnect')
        self.terminal_task = asyncio.create_task(self.terminal_input(), name='terminal-input')
        if os.getenv('WEB_UI_ENABLED', 'true').lower() not in ('0', 'false', 'no'):
            try:
                self.dashboard = Dashboard(self, asyncio.get_running_loop(),
                                           int(os.getenv('WEB_UI_PORT', '8765')))
                self.dashboard.start()
            except (OSError, ValueError):
                self.dashboard = None
                logger.exception('本機後台啟動失敗；請檢查 WEB_UI_PORT 是否可用')

    async def reload_all_cogs(self):
        async with self.reload_lock:
            results = {}
            for name in self.cog_names():
                try:
                    if name in self.extensions:
                        await self.reload_extension(name)
                    else:
                        await self.load_extension(name)
                    results[name] = True
                except Exception:
                    logger.exception('重載模組失敗：%s', name)
                    results[name] = False
            return results

    async def terminal_input(self):
        await self.wait_until_ready()
        while not self.shutting_down:
            try:
                user_input = await aioconsole.ainput('後台指令（sync / reload / restart）> ')
                text = user_input.strip()
                if text.lower() == 'sync':
                    synced = await self.tree.sync()
                    print(f'已同步 {len(synced)} 個指令')
                elif text.lower() == 'reload':
                    print(format_reload(await self.reload_all_cogs()))
                elif text.lower() == 'restart':
                    print('機器人即將完整重新啟動。' if self.request_restart() else '機器人已在重新啟動。')
                    return
                elif text:
                    print('未知指令；可用 sync、reload、restart。發送訊息請使用本機網頁。')
            except EOFError:
                logger.info('終端機輸入已關閉，停止讀取')
                return
            except Exception:
                logger.exception('後台指令失敗')

    async def on_ready(self):
        logger.info('%s 已上線', self.user)

    async def on_message(self, message):
        if not message.author.bot:
            await self.process_commands(message)

    async def on_command_error(self, ctx, error):
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.NoPrivateMessage):
            message = '這個指令只能在伺服器使用。'
        elif isinstance(error, commands.NotOwner):
            message = '只有機器人擁有者可以使用這個指令。'
        elif isinstance(error, commands.UserInputError):
            message = '指令參數不完整或格式錯誤。'
        else:
            logger.error('文字指令失敗', exc_info=(type(error), error, error.__traceback__))
            message = '指令執行失敗，詳細錯誤已記錄。'
        await ctx.send(message)

    async def close(self):
        self.shutting_down = True
        if self.dashboard is not None:
            await self.dashboard.close()
        tasks = [task for task in (self.terminal_task, self.database_task)
                 if task is not None and task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await super().close()
        finally:
            if self.db is not None:
                pool, self.db = self.db, None
                try:
                    await asyncio.wait_for(pool.close(), timeout=10)
                except Exception:
                    pool.terminate()
                    logger.exception('資料庫關閉逾時或失敗')


def main():
    load_dotenv(BASE_DIR / '.env')
    handler = RotatingFileHandler(BASE_DIR / 'cogs' / 'bot.log', maxBytes=2_000_000,
                                  backupCount=3, encoding='utf-8')
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()],
                        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
    token = os.getenv('DISCORD_TOKEN')
    if not token:
        raise RuntimeError('請在 .env 設定 DISCORD_TOKEN')
    bot = MyBot()
    bot.run(token, log_handler=None)
    if bot.restart_requested:
        # The old bot has closed its web server, Discord connection and DB pool.
        # Start the replacement only after the loop and file handlers are closed.
        logging.shutdown()
        subprocess.Popen([sys.executable, str(BASE_DIR / 'main.py'), *sys.argv[1:]],
                         cwd=BASE_DIR, close_fds=True)


if __name__ == '__main__':
    main()
