import asyncio
from collections import deque
import importlib.metadata
import logging
from logging.handlers import RotatingFileHandler
import os
import random
import queue
import shlex
import shutil
import sys
import threading
import time

import discord
from discord.ext import commands
import yt_dlp
from yt_dlp.version import __version__ as YTDLP_VERSION

from bot_utils import BASE_DIR

logger = logging.getLogger(__name__)
_log_setup_lock = threading.Lock()
MAX_QUEUE = 100


def numeric_setting(name, default, minimum, maximum, cast=float):
    try:
        value = cast(os.getenv(name, str(default)))
        if not minimum <= value <= maximum:
            raise ValueError(name)
        return value
    except (ValueError, TypeError):
        logger.warning('%s 設定無效，使用預設值 %s', name, default)
        return default


def ffmpeg_audio_options():
    threads = numeric_setting('MUSIC_FFMPEG_THREADS', min(4, os.cpu_count() or 1), 1, 16, int)
    return (f'-vn -loglevel warning -threads {threads} '
            '-frame_duration 20 -application audio -compression_level 5')
YDL_OPTIONS = {
    'format': 'bestaudio[ext=webm]/bestaudio/best',
    # Follow top-level redirects; flatten only individual playlist entries.
    'extract_flat': 'in_playlist', 'quiet': True, 'default_search': 'ytsearch',
    'playlistend': MAX_QUEUE,
    'socket_timeout': 15, 'retries': 2, 'extractor_retries': 2,
}
STREAM_OPTIONS = {
    'format': 'bestaudio[ext=webm]/bestaudio/best',
    'noplaylist': True, 'quiet': True,
    'socket_timeout': 15, 'retries': 2, 'extractor_retries': 2,
}
FFMPEG_OPTIONS = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -rw_timeout 15000000',
    'options': ffmpeg_audio_options(),
}


def diagnostic_logger(name, filename):
    log = logging.getLogger(name)
    log.setLevel(logging.INFO)
    with _log_setup_lock:
        if not log.handlers:
            handler = RotatingFileHandler(BASE_DIR / 'cogs' / filename,
                                          maxBytes=2_000_000, backupCount=3, encoding='utf-8')
            handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
            log.addHandler(handler)
    return log


class YTDLPLogger:
    def __init__(self):
        self.logger = diagnostic_logger('music.yt_dlp', 'yt_dlp.log')

    def debug(self, message):
        if not message.startswith('[debug] '):
            self.logger.info(message)

    def warning(self, message):
        self.logger.warning(message)

    def error(self, message):
        self.logger.error(message)


def find_js_runtime(runtime):
    path = os.getenv(f'{runtime.upper()}_PATH') or shutil.which(runtime)
    if path:
        return path
    local_appdata = os.getenv('LOCALAPPDATA')
    if local_appdata:
        candidate = os.path.join(local_appdata, 'Microsoft', 'WinGet', 'Links', f'{runtime}.exe')
        if os.path.isfile(candidate):
            return candidate
    if runtime == 'node' and os.getenv('ProgramFiles'):
        candidate = os.path.join(os.environ['ProgramFiles'], 'nodejs', 'node.exe')
        if os.path.isfile(candidate):
            return candidate
    return None


def extraction_options(base):
    options = dict(base, logger=YTDLPLogger(), no_warnings=False)
    runtimes = {runtime: {'path': path} for runtime in ('deno', 'node')
                if (path := find_js_runtime(runtime))}
    if runtimes:
        options['js_runtimes'] = runtimes
    return options


def extract_info(url, options):
    with yt_dlp.YoutubeDL(extraction_options(options)) as ydl:
        return ydl.extract_info(url, download=False)


class FFmpegLogSink:
    """discord.py drains stderr into this sink on its dedicated reader thread."""
    def __init__(self):
        self.logger = diagnostic_logger('music.ffmpeg', 'ffmpeg.log')

    def write(self, data):
        text = data.decode('utf-8', errors='replace').strip()
        if text:
            self.logger.warning(text)
        return len(data)


class CheckedOpusAudio(discord.FFmpegOpusAudio):
    def __init__(self, *args, **kwargs):
        self.packets_read = 0
        self.pending_packet = None
        kwargs['stderr'] = FFmpegLogSink()
        # In discord.py, codec='libopus' means COPY an existing Opus stream.
        # codec=None selects actual libopus encoding, enforcing 20 ms frames.
        kwargs['codec'] = None
        super().__init__(*args, **kwargs)
        self.raise_process_priority()

    def raise_process_priority(self):
        if os.name != 'nt' or os.getenv('MUSIC_FFMPEG_PRIORITY', 'above_normal') != 'above_normal':
            return
        # Only this FFmpeg process; leave Discord/network/Python scheduling alone.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.SetPriorityClass.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x0200, False, self._process.pid)
        if not handle:
            logger.warning('無法取得 FFmpeg 排程控制權；沿用一般優先度')
            return
        try:
            if not kernel.SetPriorityClass(handle, 0x00008000):
                logger.warning('FFmpeg 提高優先度失敗，Windows error %s', ctypes.get_last_error())
        finally:
            kernel.CloseHandle(handle)

    def read(self):
        if self.pending_packet is not None:
            packet, self.pending_packet = self.pending_packet, None
            return packet
        while True:
            packet = super().read()
            if packet.startswith((b'OpusHead', b'OpusTags')):
                continue
            if packet:
                self.packets_read += 1
            elif not self.packets_read:
                raise RuntimeError('FFmpeg 沒有輸出音訊，請查看 cogs/ffmpeg.log')
            return packet


class BufferedOpusAudio(discord.AudioSource):
    """Read ahead on a producer thread; never block the player's 20 ms clock."""
    SILENCE = b'\xf8\xff\xfe'

    def __init__(self, source, buffer_seconds=None, prefill_seconds=None):
        self.source = source
        seconds = buffer_seconds if buffer_seconds is not None else numeric_setting('MUSIC_BUFFER_SECONDS', 10, 1, 30)
        prefill = prefill_seconds if prefill_seconds is not None else numeric_setting('MUSIC_PREFILL_SECONDS', 3, 0.02, 10)
        capacity = max(1, int(seconds * 50))
        self.prefill_packets = min(capacity, max(1, int(prefill * 50)))
        self.packets = queue.Queue(maxsize=capacity)
        self.stopped = threading.Event()
        self.ready = threading.Event()
        self.done = threading.Event()
        self.pending_packet = None
        self.started = False
        self.error = None
        self.underruns = 0
        self.last_warning = 0
        self.cleanup_lock = threading.Lock()
        self.worker = threading.Thread(target=self.produce, name='music-buffer', daemon=True)
        self.worker.start()

    def is_opus(self):
        return True

    def produce(self):
        try:
            while not self.stopped.is_set():
                packet = self.source.read()
                if not packet:
                    break
                while not self.stopped.is_set():
                    try:
                        self.packets.put(packet, timeout=0.1)
                        break
                    except queue.Full:
                        continue
                if self.packets.qsize() >= self.prefill_packets:
                    self.ready.set()
        except Exception as error:
            if not self.stopped.is_set():
                self.error = error
        finally:
            self.done.set()
            self.ready.set()

    def read(self):
        if self.stopped.is_set():
            return b''
        if self.pending_packet is not None:
            packet, self.pending_packet = self.pending_packet, None
            return packet
        if not self.started:
            if not self.ready.wait(timeout=25):
                raise RuntimeError('音訊預緩衝逾時')
            self.started = True
        try:
            return self.packets.get_nowait()
        except queue.Empty:
            if self.done.is_set():
                # The producer may have queued its last packet just before done.
                try:
                    return self.packets.get_nowait()
                except queue.Empty:
                    if self.error:
                        raise self.error
                    return b''
            self.underruns += 1
            now = time.monotonic()
            if now - self.last_warning >= 10:
                logger.warning('音訊緩衝耗盡，暫送靜音；underflows=%s', self.underruns)
                self.last_warning = now
            # Preserve pacing during a long network outage instead of burst catch-up.
            return self.SILENCE

    def cleanup(self):
        lock = getattr(self, 'cleanup_lock', None)
        if lock is None:
            return
        with lock:
            if self.stopped.is_set():
                return
            self.stopped.set()
            self.ready.set()
            try:
                self.source.cleanup()
            finally:
                if self.worker is not threading.current_thread():
                    self.worker.join(timeout=1)


class MusicControlView(discord.ui.View):
    def __init__(self, cog, ctx, session, playback_id):
        super().__init__(timeout=3600)
        self.cog = cog
        self.ctx = ctx
        self.session = session
        self.playback_id = playback_id
        enabled = cog.loops.get(ctx.guild.id, False)
        self.toggle_loop.label = f"循環: {'開' if enabled else '關'}"
        self.toggle_loop.style = discord.ButtonStyle.green if enabled else discord.ButtonStyle.gray

    async def interaction_check(self, interaction):
        guild = interaction.guild
        if (guild is None or not self.cog.valid_session(guild.id, self.session)
                or self.cog.playback_ids.get(guild.id) != self.playback_id):
            await interaction.response.send_message('這個播放面板已失效。', ephemeral=True)
            return False
        reason = self.cog.control_error(guild, interaction.user)
        if reason:
            await interaction.response.send_message(reason, ephemeral=True)
            return False
        return True

    @discord.ui.button(label='循環: 關', style=discord.ButtonStyle.gray)
    async def toggle_loop(self, interaction, button):
        guild_id = interaction.guild.id
        enabled = not self.cog.loops.get(guild_id, False)
        self.cog.loops[guild_id] = enabled
        button.label = f"循環: {'開' if enabled else '關'}"
        button.style = discord.ButtonStyle.green if enabled else discord.ButtonStyle.gray
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label='暫停/繼續', style=discord.ButtonStyle.blurple)
    async def toggle(self, interaction, button):
        voice = interaction.guild.voice_client
        if voice.is_playing():
            voice.pause()
            message = '已暫停'
        elif voice.is_paused():
            voice.resume()
            message = '已繼續'
        else:
            message = '目前沒有播放中的歌曲'
        await interaction.response.send_message(message, ephemeral=True)

    @discord.ui.button(label='跳過', style=discord.ButtonStyle.green)
    async def skip(self, interaction, button):
        self.cog.current_track.pop(interaction.guild.id, None)
        interaction.guild.voice_client.stop()
        await interaction.response.send_message('已跳過', ephemeral=True)

    @discord.ui.button(label='隨機打亂', style=discord.ButtonStyle.blurple, emoji='🔀')
    async def shuffle_button(self, interaction, button):
        await interaction.response.send_message(self.cog.shuffle_queue(interaction.guild.id), ephemeral=True)

    @discord.ui.button(label='停止', style=discord.ButtonStyle.red)
    async def stop_button(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        stopped = await self.cog.clear_queue(interaction.guild, expected_session=self.session,
                                             expected_playback_id=self.playback_id)
        await interaction.followup.send('已停止' if stopped else '這個播放面板已失效。', ephemeral=True)

    async def on_error(self, interaction, error, item):
        logger.error('Music control failed', exc_info=(type(error), error, error.__traceback__))
        if interaction.response.is_done():
            await interaction.followup.send('操作失敗，詳細錯誤已記錄。', ephemeral=True)
        else:
            await interaction.response.send_message('操作失敗，詳細錯誤已記錄。', ephemeral=True)


class Music(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.queues = {}
        self.loops = {}
        self.current_track = {}
        self.panel_messages = {}
        self.views = {}
        self.sessions = {}
        self.playback_ids = {}
        self.playback_sequence = 0
        self.play_locks = {}
        self.connection_locks = {}
        self.tasks = set()
        self.closed = False

    def get_queue(self, guild_id):
        return self.queues.setdefault(guild_id, deque())

    def lock(self, collection, guild_id):
        return collection.setdefault(guild_id, asyncio.Lock())

    def valid_session(self, guild_id, session):
        return not self.closed and self.sessions.get(guild_id, 0) == session

    def invalidate(self, guild_id):
        self.sessions[guild_id] = self.sessions.get(guild_id, 0) + 1
        self.get_queue(guild_id).clear()
        self.loops.pop(guild_id, None)
        self.current_track.pop(guild_id, None)
        self.playback_ids.pop(guild_id, None)
        view = self.views.pop(guild_id, None)
        if view:
            view.stop()

    @staticmethod
    def control_error(guild, user):
        voice = guild.voice_client
        state = getattr(user, 'voice', None)
        if not voice or not voice.is_connected():
            return '機器人目前沒有連線到語音頻道。'
        if not state or state.channel != voice.channel:
            return '你必須跟機器人在同一個語音頻道才能控制。'
        return None

    async def notify(self, ctx, message):
        try:
            await ctx.send(message)
        except discord.HTTPException:
            logger.exception('無法發送音樂狀態通知')

    async def remove_panel(self, guild_id):
        view = self.views.pop(guild_id, None)
        if view:
            view.stop()
        message = self.panel_messages.pop(guild_id, None)
        if message:
            try:
                await message.delete()
            except discord.HTTPException:
                logger.debug('無法刪除舊播放面板', exc_info=True)

    async def clear_queue(self, guild, expected_session=None, expected_playback_id=None):
        if expected_session is not None and not self.valid_session(guild.id, expected_session):
            return False
        if expected_playback_id is not None and self.playback_ids.get(guild.id) != expected_playback_id:
            return False
        self.invalidate(guild.id)
        async with self.lock(self.connection_locks, guild.id):
            await self.remove_panel(guild.id)
            if guild.voice_client:
                await guild.voice_client.disconnect()
        return True

    async def cog_unload(self):
        self.closed = True
        for guild_id in list(self.queues):
            self.invalidate(guild_id)
        tasks = [task for task in self.tasks if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for guild_id in list(self.queues):
            guild = self.bot.get_guild(guild_id)
            try:
                if guild:
                    await self.clear_queue(guild)
                else:
                    await self.remove_panel(guild_id)
            except discord.HTTPException:
                logger.exception('Music 卸載時清理失敗')

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if self.bot.user and member.id == self.bot.user.id and after.channel is None:
            voice = member.guild.voice_client
            if voice and voice.is_connected():
                return
            self.invalidate(member.guild.id)
            await self.remove_panel(member.guild.id)

    def schedule_finished(self, ctx, session, playback_id, error):
        if not self.valid_session(ctx.guild.id, session):
            return
        task = asyncio.create_task(self.playback_finished(ctx, session, playback_id, error))
        self.tasks.add(task)
        def finished(done):
            self.tasks.discard(done)
            if not done.cancelled():
                try:
                    done.result()
                except Exception:
                    logger.exception('音樂播放工作失敗')
        task.add_done_callback(finished)

    async def playback_finished(self, ctx, session, playback_id, error):
        guild_id = ctx.guild.id
        if (not self.valid_session(guild_id, session)
                or self.playback_ids.get(guild_id) != playback_id):
            return
        self.playback_ids.pop(guild_id, None)
        if error:
            logger.error('Voice playback failed for guild %s: %s', guild_id, error)
            self.loops[guild_id] = False
            self.current_track.pop(guild_id, None)
            await self.notify(ctx, '播放失敗，已跳過；請查看 cogs/ffmpeg.log。')
        await self.play_next(ctx, session)

    async def update_panel(self, ctx, track, session, playback_id):
        guild_id = ctx.guild.id
        url, title, thumbnail = track
        embed = discord.Embed(title='正在播放',
                              description=f'**[{discord.utils.escape_markdown(title[:1000])}]({url})**',
                              color=discord.Color.red())
        if thumbnail:
            embed.set_thumbnail(url=thumbnail)
        if self.loops.get(guild_id):
            embed.set_footer(text='單曲循環開啟中')
        old_view = self.views.pop(guild_id, None)
        if old_view:
            old_view.stop()
        view = MusicControlView(self, ctx, session, playback_id)
        message = self.panel_messages.get(guild_id)
        try:
            if message:
                try:
                    await message.edit(embed=embed, view=view)
                except discord.NotFound:
                    message = await ctx.send(embed=embed, view=view)
            else:
                message = await ctx.send(embed=embed, view=view)
        except discord.HTTPException:
            view.stop()
            logger.exception('播放已開始，但面板發送失敗')
            return
        if not self.valid_session(guild_id, session):
            view.stop()
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            return
        self.panel_messages[guild_id] = message
        self.views[guild_id] = view

    async def play_next(self, ctx, session=None):
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            await self._play_next(ctx, session)
        finally:
            self.tasks.discard(task)

    async def _play_next(self, ctx, session=None):
        guild_id = ctx.guild.id
        if session is None:
            session = self.sessions.get(guild_id, 0)
        async with self.lock(self.play_locks, guild_id):
            while self.valid_session(guild_id, session):
                voice = ctx.guild.voice_client
                if not voice or not voice.is_connected() or voice.is_playing() or voice.is_paused():
                    return
                queue = self.get_queue(guild_id)
                if self.loops.get(guild_id) and guild_id in self.current_track:
                    track = self.current_track[guild_id]
                elif queue:
                    track = queue.popleft()
                else:
                    self.current_track.pop(guild_id, None)
                    self.playback_ids.pop(guild_id, None)
                    await self.remove_panel(guild_id)
                    return
                source = None
                try:
                    info = await asyncio.wait_for(
                        asyncio.to_thread(extract_info, track[0], STREAM_OPTIONS), timeout=45
                    )
                    if not self.valid_session(guild_id, session):
                        return
                    if 'entries' in info:
                        info = next(entry for entry in info['entries'] if entry)
                    options = dict(FFMPEG_OPTIONS)
                    options['options'] = ffmpeg_audio_options()
                    headers = info.get('http_headers') or {}
                    header_text = ''.join(f'{key}: {value}\r\n' for key, value in headers.items()
                                          if '\r' not in str(key) + str(value)
                                          and '\n' not in str(key) + str(value))
                    if header_text:
                        options['before_options'] += ' -headers ' + shlex.quote(header_text)
                    raw_source = CheckedOpusAudio(info['url'],
                                                 executable=os.getenv('FFMPEG_PATH') or 'ffmpeg', **options)
                    try:
                        source = BufferedOpusAudio(raw_source)
                    except Exception:
                        raw_source.cleanup()
                        raise
                    source.pending_packet = await asyncio.wait_for(asyncio.to_thread(source.read), timeout=30)
                    if not self.valid_session(guild_id, session):
                        source.cleanup()
                        return
                    if ctx.guild.voice_client is not voice or not voice.is_connected():
                        source.cleanup()
                        return
                    playback_id = self.playback_sequence + 1
                    loop = asyncio.get_running_loop()
                    def after(error, sid=session, pid=playback_id):
                        if not loop.is_closed():
                            loop.call_soon_threadsafe(self.schedule_finished, ctx, sid, pid, error)
                    voice.play(source, after=after)
                    self.playback_sequence = playback_id
                    self.playback_ids[guild_id] = playback_id
                    self.current_track[guild_id] = track
                except asyncio.CancelledError:
                    if source:
                        source.cleanup()
                    raise
                except Exception:
                    if source:
                        source.cleanup()
                    if not self.valid_session(guild_id, session):
                        return
                    logger.exception('歌曲播放失敗，guild %s', guild_id)
                    self.loops[guild_id] = False
                    self.current_track.pop(guild_id, None)
                    await self.notify(ctx, '歌曲無法播放，已跳過；請查看 yt_dlp.log 與 ffmpeg.log。')
                    continue
                await self.update_panel(ctx, track, session, playback_id)
                return

    @commands.command(name='play', aliases=['p'])
    @commands.guild_only()
    async def play(self, ctx, *, search: str):
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            await self.play_request(ctx, search)
        finally:
            self.tasks.discard(task)

    async def play_request(self, ctx, search):
        if self.closed:
            return
        self.get_queue(ctx.guild.id)
        session = self.sessions.get(ctx.guild.id, 0)
        async with self.lock(self.connection_locks, ctx.guild.id):
            if not self.valid_session(ctx.guild.id, session):
                return
            if not ctx.author.voice or not ctx.author.voice.channel:
                await ctx.send('請先進入語音頻道。')
                return
            voice = ctx.guild.voice_client
            if voice:
                reason = self.control_error(ctx.guild, ctx.author)
                if reason:
                    await ctx.send(reason)
                    return
            channel = voice.channel if voice else ctx.author.voice.channel
            permissions = channel.permissions_for(ctx.guild.me)
            if not permissions.connect or not permissions.speak:
                await ctx.send('機器人缺少這個語音頻道的「連線」或「說話」權限。')
                return
            if not voice:
                await channel.connect(self_deaf=True)
            if not self.valid_session(ctx.guild.id, session):
                return
            state = ctx.guild.me.voice
            if state and (state.mute or state.suppress):
                await ctx.send('機器人被伺服器靜音，或尚未獲准在舞台頻道發言。')
                return
        message = await ctx.send('讀取中…')
        try:
            info = await asyncio.wait_for(asyncio.to_thread(extract_info, search, YDL_OPTIONS), timeout=45)
            if not self.valid_session(ctx.guild.id, session):
                await message.edit(content='這次點歌已取消。')
                return
            reason = self.control_error(ctx.guild, ctx.author)
            if reason:
                await message.edit(content=reason)
                return
            entries = info.get('entries') if 'entries' in info else [info]
            queue = self.get_queue(ctx.guild.id)
            count = 0
            for entry in entries or []:
                if not entry or len(queue) >= MAX_QUEUE:
                    continue
                video_id = entry.get('id')
                url = entry.get('webpage_url') or entry.get('url')
                if not url or not url.startswith(('http://', 'https://')):
                    if not video_id:
                        continue
                    url = f'https://www.youtube.com/watch?v={video_id}'
                thumb = entry.get('thumbnail')
                if not thumb and video_id and entry.get('ie_key', 'Youtube') == 'Youtube':
                    thumb = f'https://img.youtube.com/vi/{video_id}/hqdefault.jpg'
                queue.append((url, entry.get('title') or '未知標題', thumb))
                count += 1
            await message.edit(content=f'已加入 {count} 首歌曲（待播上限 {MAX_QUEUE} 首）。')
        except Exception:
            logger.exception('點歌解析失敗')
            await message.edit(content='無法讀取歌曲，請查看 cogs/yt_dlp.log。')
            return
        await self.play_next(ctx, session)

    @commands.command(name='stop')
    @commands.guild_only()
    async def stop_cmd(self, ctx):
        reason = self.control_error(ctx.guild, ctx.author)
        if reason:
            await ctx.send(reason)
            return
        await self.clear_queue(ctx.guild)
        await ctx.send('已停止')

    def shuffle_queue(self, guild_id):
        queue = self.get_queue(guild_id)
        if len(queue) < 2:
            return '待播清單至少要有兩首歌曲才能打亂。'
        tracks = list(queue)
        random.shuffle(tracks)
        queue.clear()
        queue.extend(tracks)
        return '🔀 已打亂待播清單。'

    @commands.command(name='shuffle', help='隨機打亂待播清單')
    @commands.guild_only()
    async def shuffle(self, ctx):
        reason = self.control_error(ctx.guild, ctx.author)
        await ctx.send(reason or self.shuffle_queue(ctx.guild.id))

    @commands.command(name='musicdebug')
    @commands.is_owner()
    async def music_debug(self, ctx):
        try:
            ejs = importlib.metadata.version('yt-dlp-ejs')
        except importlib.metadata.PackageNotFoundError:
            ejs = '未安裝'
        await ctx.send('\n'.join([
            f'Python: {sys.executable}', f'yt-dlp: {YTDLP_VERSION}', f'yt-dlp-ejs: {ejs}',
            f'Deno: {find_js_runtime("deno") or "找不到"}',
            f'Node: {find_js_runtime("node") or "找不到"}',
            f'FFmpeg: {os.getenv("FFMPEG_PATH") or shutil.which("ffmpeg") or "找不到"}',
            f'轉碼設定: {ffmpeg_audio_options()}',
            f'音訊緩衝: {numeric_setting("MUSIC_BUFFER_SECONDS", 10, 1, 30)} 秒；'
            f'起播預緩衝: {numeric_setting("MUSIC_PREFILL_SECONDS", 3, 0.02, 10)} 秒',
            f'FFmpeg 排程: {os.getenv("MUSIC_FFMPEG_PRIORITY", "above_normal")}',
            '解析警告：cogs/yt_dlp.log；播放錯誤：cogs/ffmpeg.log',
        ]))


async def setup(bot):
    await bot.add_cog(Music(bot))
