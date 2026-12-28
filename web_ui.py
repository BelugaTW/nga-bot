"""A loopback-only dashboard for the running Discord bot."""

import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import secrets
import threading
import time
from urllib.parse import urlsplit

import discord

from bot_utils import BASE_DIR
from detection_settings import snowflake


logger = logging.getLogger(__name__)
ASSETS = BASE_DIR / 'web'
MAX_BODY = 16_384


def _id(value):
    return snowflake(value)


class Dashboard:
    def __init__(self, bot, loop, port=8765):
        self.bot = bot
        self.loop = loop
        self.port = int(port)
        self.token = secrets.token_urlsafe(32)
        self.user_cache = {}
        self.name_lock = asyncio.Lock()
        self.server = None
        self.thread = None

    def start(self):
        dashboard = self

        class Handler(BaseHTTPRequestHandler):
            server_version = 'BotDashboard/1.0'

            def log_message(self, format, *args):
                logger.info('Web UI: ' + format, *args)

            def _headers(self, status, content_type, size):
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(size))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('Content-Security-Policy',
                                 "default-src 'self'; script-src 'self'; style-src 'self'; "
                                 "connect-src 'self'; img-src 'self' data: https://cdn.discordapp.com https://media.discordapp.net; "
                                 "object-src 'none'; "
                                 "base-uri 'none'; frame-ancestors 'none'")
                self.end_headers()

            def _send(self, status, content, content_type='application/json; charset=utf-8'):
                if isinstance(content, (dict, list)):
                    content = json.dumps(content, ensure_ascii=False).encode('utf-8')
                elif isinstance(content, str):
                    content = content.encode('utf-8')
                self._headers(status, content_type, len(content))
                self.wfile.write(content)

            def _allowed_host(self):
                host = self.headers.get('Host', '')
                return host in (f'127.0.0.1:{dashboard.port}', f'localhost:{dashboard.port}')

            def _allowed_origin(self):
                origin = self.headers.get('Origin')
                return origin is None or origin in (
                    f'http://127.0.0.1:{dashboard.port}', f'http://localhost:{dashboard.port}')

            def _check(self, mutation=False):
                if not self._allowed_host() or (mutation and not self._allowed_origin()):
                    self._send(403, {'error': '拒絕跨站要求'})
                    return False
                if self.path.startswith('/api/') and self.headers.get('X-Dashboard-Token') != dashboard.token:
                    self._send(403, {'error': '請重新整理後台頁面'})
                    return False
                return True

            def do_GET(self):
                if not self._check():
                    return
                route = urlsplit(self.path).path
                if route == '/':
                    content = (ASSETS / 'index.html').read_text(encoding='utf-8')
                    content = content.replace('__DASHBOARD_TOKEN__', dashboard.token)
                    self._send(200, content, 'text/html; charset=utf-8')
                elif route == '/app.css':
                    self._send(200, (ASSETS / 'app.css').read_bytes(), 'text/css; charset=utf-8')
                elif route == '/app.js':
                    self._send(200, (ASSETS / 'app.js').read_bytes(), 'text/javascript; charset=utf-8')
                elif route == '/api/state':
                    self._execute('state', {})
                else:
                    self._send(404, {'error': '找不到頁面'})

            def do_POST(self):
                if not self._check(mutation=True):
                    return
                route = urlsplit(self.path).path
                actions = {'/api/detection': 'detection', '/api/response': 'response', '/api/rule': 'rule',
                           '/api/message': 'message', '/api/sync': 'sync', '/api/reload': 'reload',
                           '/api/restart': 'restart'}
                if route not in actions:
                    self._send(404, {'error': '找不到操作'})
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= MAX_BODY or self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                        raise ValueError('請傳送有效的 JSON 資料')
                    data = json.loads(self.rfile.read(length))
                    if not isinstance(data, dict):
                        raise ValueError('資料格式錯誤')
                except (ValueError, json.JSONDecodeError):
                    self._send(400, {'error': '請傳送有效的 JSON 資料'})
                    return
                self._execute(actions[route], data)

            def _execute(self, action, data):
                try:
                    future = asyncio.run_coroutine_threadsafe(dashboard.dispatch(action, data), dashboard.loop)
                    result = future.result(timeout=45)
                    self._send(200, result)
                except FutureTimeout:
                    future.cancel()
                    self._send(504, {'error': '操作逾時，請檢查 bot 日誌'})
                except (ValueError, KeyError) as exc:
                    self._send(400, {'error': str(exc)})
                except Exception:
                    logger.exception('Web UI 操作失敗: %s', action)
                    self._send(500, {'error': '操作失敗，請查看 bot 日誌'})

        self.server = ThreadingHTTPServer(('127.0.0.1', self.port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name='bot-web-ui', daemon=True)
        self.thread.start()
        logger.info('本機後台已啟動：http://localhost:%s', self.port)

    async def close(self):
        if self.server:
            await asyncio.to_thread(self.server.shutdown)
            self.server.server_close()
            self.server = None

    def _guild(self, value):
        guild = self.bot.get_guild(_id(value))
        if guild is None:
            raise ValueError('找不到該伺服器')
        return guild

    def _channel(self, guild, value):
        channel = guild.get_channel_or_thread(_id(value))
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            raise ValueError('請選擇有效的文字頻道或討論串')
        return channel

    async def leaderboard_users(self, rows):
        """Resolve display names, usernames and avatars with the bot connection."""
        async with self.name_lock:
            now = time.monotonic()
            semaphore = asyncio.Semaphore(5)

            async def resolve(user_id):
                cached = self.bot.get_user(user_id)
                if cached is not None:
                    identity = (cached.display_name, cached.name, str(cached.display_avatar.url))
                    self.user_cache[user_id] = (identity, now + 3600)
                    return identity
                entry = self.user_cache.get(user_id)
                if entry and entry[1] > now:
                    return entry[0]
                if not self.bot.is_ready():
                    return (None, None, None)
                async with semaphore:
                    try:
                        user = await asyncio.wait_for(self.bot.fetch_user(user_id), timeout=5)
                        identity = (user.display_name, user.name, str(user.display_avatar.url))
                        ttl = 3600
                    except (discord.HTTPException, asyncio.TimeoutError) as error:
                        logger.warning('排行榜使用者 %s 資料查詢失敗：%s', user_id, error)
                        identity = (None, None, None)
                        ttl = 300
                    self.user_cache[user_id] = (identity, time.monotonic() + ttl)
                    return identity

            identities = await asyncio.gather(*(resolve(int(row['user_id'])) for row in rows))
            return [{'user_id': str(row['user_id']), 'name': identity[0],
                     'username': identity[1], 'avatar': identity[2], 'count': row['count']}
                    for row, identity in zip(rows, identities)]

    async def dispatch(self, action, data):
        if action == 'state':
            music = self.bot.get_cog('Music')
            guilds = []
            for guild in sorted(self.bot.guilds, key=lambda g: g.name.casefold()):
                channels = [*guild.text_channels, *guild.threads]
                channels.sort(key=lambda c: (getattr(c, 'position', 0), c.name.casefold()))
                current = music.current_track.get(guild.id) if music else None
                queue = music.queues.get(guild.id, ()) if music else ()
                guilds.append({
                    'id': str(guild.id), 'name': guild.name,
                    'avatar': str(guild.icon.url) if guild.icon else None,
                    'channels': [{'id': str(c.id), 'name': c.name,
                                  'enabled': self.bot.detection_settings.allows(guild.id, c.id)}
                                 for c in channels],
                    'music': {'playing': str(current[1]) if isinstance(current, (tuple, list)) and len(current) > 1 else '',
                              'queued': len(queue), 'loop': bool(music.loops.get(guild.id)) if music else False},
                })
            cog = self.bot.get_cog('ResponseManager')
            counter = self.bot.get_cog('WordCounter')
            rows = []
            database = self.bot.db is not None
            if database:
                try:
                    rows = await self.bot.db.fetch(
                        'SELECT user_id, count FROM nword_stats ORDER BY count DESC, user_id ASC LIMIT 10')
                except Exception:
                    logger.exception('Web UI 排行榜查詢失敗')
                    database = False
            leaderboard = await self.leaderboard_users(rows)
            return {'ready': self.bot.is_ready(), 'bot': str(self.bot.user) if self.bot.user else '啟動中',
                    'bot_avatar': str(self.bot.user.display_avatar.url) if self.bot.user else None,
                    'database': database, 'guilds': guilds,
                    'responses': cog.responses if cog else {},
                    'rules': {kind: {'global': rules.data['global'],
                                     'guilds': {item['id']: rules.sections(item['id']) for item in guilds}}
                              for kind, rules in (('keyword', counter.rules if counter else self.bot.keyword_rules),
                                                  ('response', cog.rules if cog else self.bot.response_rules)) if rules},
                    'leaderboard': leaderboard}
        if action == 'detection':
            guild = self._guild(data['guild_id'])
            channel = self._channel(guild, data['channel_id'])
            enabled = data['enabled']
            if not isinstance(enabled, bool):
                raise ValueError('啟用狀態必須是 true 或 false')
            changed = await self.bot.detection_settings.set_enabled(guild.id, channel.id, enabled)
            return {'ok': True, 'changed': changed}
        if action in ('rule', 'response'):
            if action == 'response':
                data = {'kind': 'response', 'scope': 'global',
                        'operation': 'delete' if data.get('value') is None else
                        ('edit' if data.get('original_keyword') else 'add'),
                        'keyword': data.get('original_keyword', data.get('keyword')),
                        'new_keyword': data.get('keyword'), 'value': data.get('value')}
            kind = data.get('kind')
            if kind not in ('keyword', 'response'):
                raise ValueError('無效的規則類型')
            rules = self.bot.keyword_rules if kind == 'keyword' else self.bot.response_rules
            if rules is None:
                cog = self.bot.get_cog('WordCounter' if kind == 'keyword' else 'ResponseManager')
                rules = cog.rules if cog else None
            if rules is None:
                raise ValueError('規則模組尚未載入')
            scope = data.get('scope')
            guild_id = self._guild(data.get('guild_id')).id if scope != 'global' else None
            await rules.change(scope, data.get('operation'), guild_id,
                               data.get('keyword'), data.get('new_keyword'), data.get('value'))
            return {'ok': True}
        if action == 'message':
            guild = self._guild(data['guild_id'])
            channel = self._channel(guild, data['channel_id'])
            content = data['content']
            if not isinstance(content, str) or not content.strip() or len(content) > 2000:
                raise ValueError('訊息需為 1 到 2000 字')
            await channel.send(content, allowed_mentions=discord.AllowedMentions.none())
            return {'ok': True}
        if action == 'sync':
            synced = await self.bot.tree.sync()
            return {'ok': True, 'message': f'已同步 {len(synced)} 個指令'}
        if action == 'reload':
            results = await self.bot.reload_all_cogs()
            failed = [name for name, ok in results.items() if not ok]
            return {'ok': not failed, 'message': '全部模組已重新載入' if not failed else '重載失敗：' + '、'.join(failed)}
        if action == 'restart':
            started = self.bot.request_restart()
            return {'ok': started, 'message': '機器人即將完整重新啟動' if started else '機器人已在重新啟動'}
        raise ValueError('未知操作')
