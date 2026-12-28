"""Offline regression checks. No login, real database, or FFmpeg process."""
import asyncio
import json
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord import app_commands

import main
from bot_utils import owner_check, write_json_atomic
from cogs.counter import count_words, LeaderboardView, WordCounter
from cogs.music import CheckedOpusAudio, Music, MusicControlView
from cogs.responses import ResponseManager
from import_counts import read_counts
from detection_settings import DetectionSettings, keyword_detection_enabled


def context():
    state = {'playing': False, 'paused': False, 'connected': True}
    voice = SimpleNamespace(channel=object())
    voice.is_connected = lambda: state['connected']
    voice.is_playing = lambda: state['playing']
    voice.is_paused = lambda: state['paused']
    def play(source, after):
        if state['playing']:
            raise RuntimeError('Already playing')
        state['playing'] = True
        voice.after = after
    async def disconnect():
        state['connected'] = False
    voice.play = Mock(side_effect=play)
    voice.disconnect = AsyncMock(side_effect=disconnect)
    voice.stop = Mock(side_effect=lambda: state.update(playing=False))
    guild = SimpleNamespace(id=1, voice_client=voice)
    author = SimpleNamespace(voice=SimpleNamespace(channel=voice.channel))
    panel = SimpleNamespace(edit=AsyncMock(), delete=AsyncMock())
    ctx = SimpleNamespace(guild=guild, author=author, send=AsyncMock(return_value=panel))
    bot = SimpleNamespace(user=None, get_guild=lambda gid: guild)
    return bot, ctx, voice, state


def interaction(client=None, user=None, guild=None):
    return SimpleNamespace(
        client=client, user=user, guild=guild,
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(),
                                 edit_message=AsyncMock(), is_done=lambda: False),
        followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock(),
    )


class PureChecks(unittest.TestCase):
    def test_detection_defaults_deny_and_dms_are_excluded(self):
        with TemporaryDirectory() as directory:
            settings = DetectionSettings(Path(directory) / 'channels.json')
            bot = SimpleNamespace(detection_settings=settings)
            message = SimpleNamespace(guild=SimpleNamespace(id=10), channel=SimpleNamespace(id=20))
            self.assertFalse(keyword_detection_enabled(bot, message))
            settings.channels[10] = frozenset([20])
            self.assertTrue(keyword_detection_enabled(bot, message))
            message.guild = None
            self.assertFalse(keyword_detection_enabled(bot, message))

    def test_detection_is_per_guild_and_threads_require_their_own_id(self):
        with TemporaryDirectory() as directory:
            settings = DetectionSettings(Path(directory) / 'channels.json')
            settings.channels[10] = frozenset([20])
            bot = SimpleNamespace(detection_settings=settings)
            message = SimpleNamespace(guild=SimpleNamespace(id=11), channel=SimpleNamespace(id=20))
            self.assertFalse(keyword_detection_enabled(bot, message))
            message.guild.id = 10
            message.channel = SimpleNamespace(id=21, parent_id=20)
            self.assertFalse(keyword_detection_enabled(bot, message))

    def test_invalid_detection_settings_are_not_silently_overwritten(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'channels.json'
            for invalid in ('[]', '{"10": "20"}', '{"10": [true]}', '{"10": [0]}'):
                path.write_text(invalid, encoding='utf-8')
                with self.assertRaises(ValueError):
                    DetectionSettings(path)
                self.assertEqual(path.read_text(), invalid)

    def test_buffer_cleanup_stops_full_producer_and_is_idempotent(self):
        from cogs.music import BufferedOpusAudio
        raw = Mock(read=Mock(return_value=b'audio'))
        source = BufferedOpusAudio(raw, buffer_seconds=0.04, prefill_seconds=0.02)
        self.assertTrue(source.ready.wait(1))
        deadline = time.monotonic() + 1
        while not source.packets.full() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertTrue(source.packets.full())
        source.cleanup()
        source.cleanup()
        self.assertFalse(source.worker.is_alive())
        raw.cleanup.assert_called_once()

    def test_buffer_waits_for_prefill(self):
        from cogs.music import BufferedOpusAudio
        second_entered, third_entered = threading.Event(), threading.Event()
        allow_second, allow_third = threading.Event(), threading.Event()
        calls = 0
        def read():
            nonlocal calls
            calls += 1
            if calls == 1:
                return b'one'
            if calls == 2:
                second_entered.set()
                allow_second.wait(2)
                return b'two'
            if calls == 3:
                third_entered.set()
                allow_third.wait(2)
                return b'three'
            return b''
        raw = Mock(read=Mock(side_effect=read))
        source = BufferedOpusAudio(raw, buffer_seconds=1, prefill_seconds=0.061)
        try:
            self.assertTrue(second_entered.wait(1))
            self.assertFalse(source.ready.is_set())
            allow_second.set()
            self.assertTrue(third_entered.wait(1))
            self.assertFalse(source.ready.is_set())
            allow_third.set()
            self.assertTrue(source.ready.wait(1))
            self.assertEqual(source.read(), b'one')
        finally:
            allow_second.set()
            allow_third.set()
            source.cleanup()

    def test_buffer_preserves_packet_order_and_eof(self):
        from cogs.music import BufferedOpusAudio
        raw = Mock(read=Mock(side_effect=[b'one', b'two', b'three', b'']))
        source = BufferedOpusAudio(raw, buffer_seconds=1, prefill_seconds=0.02)
        try:
            self.assertTrue(source.ready.wait(1))
            self.assertTrue(source.done.wait(1))
            self.assertEqual([source.read() for _ in range(4)], [b'one', b'two', b'three', b''])
        finally:
            source.cleanup()
        self.assertFalse(source.worker.is_alive())
        raw.cleanup.assert_called_once()

    def test_buffer_underrun_is_nonblocking_and_does_not_drop_audio(self):
        from cogs.music import BufferedOpusAudio
        release = threading.Event()
        blocked = threading.Event()
        calls = 0
        def read():
            nonlocal calls
            calls += 1
            if calls == 1:
                return b'one'
            if calls == 2:
                blocked.set()
                release.wait(2)
                return b'two'
            return b''
        raw = Mock(read=Mock(side_effect=read), cleanup=Mock(side_effect=release.set))
        source = BufferedOpusAudio(raw, buffer_seconds=1, prefill_seconds=0.02)
        try:
            self.assertTrue(blocked.wait(1))
            self.assertEqual(source.read(), b'one')
            start = time.monotonic()
            with patch('cogs.music.logger.warning'):
                self.assertEqual(source.read(), source.SILENCE)
            self.assertLess(time.monotonic() - start, 0.02)
            release.set()
            self.assertTrue(source.done.wait(1))
            self.assertEqual(source.read(), b'two')
        finally:
            source.cleanup()

    def test_buffer_propagates_decoder_error(self):
        from cogs.music import BufferedOpusAudio
        raw = Mock(read=Mock(side_effect=RuntimeError('decoder failed')))
        source = BufferedOpusAudio(raw, buffer_seconds=1, prefill_seconds=0.02)
        try:
            with self.assertRaisesRegex(RuntimeError, 'decoder failed'):
                source.read()
        finally:
            source.cleanup()

    def test_top_level_playlist_redirect_is_followed_but_songs_stay_flat(self):
        from yt_dlp import YoutubeDL
        from cogs.music import YDL_OPTIONS
        playlist = {'_type': 'playlist', 'id': 'fixture', 'entries': []}
        redirect = {'_type': 'url', 'url': 'https://www.youtube.com/playlist?list=fixture',
                    'ie_key': 'YoutubeTab'}
        with YoutubeDL(dict(YDL_OPTIONS, logger=Mock())) as ydl:
            with patch.object(ydl, 'extract_info', return_value=playlist) as follow:
                result = ydl.process_ie_result(dict(redirect), download=False)
                self.assertEqual(result['_type'], 'playlist')
                follow.assert_called_once()
            song = {'_type': 'url', 'url': 'https://www.youtube.com/watch?v=fixture',
                    'id': 'fixture', 'ie_key': 'Youtube'}
            with patch.object(ydl, 'extract_info') as follow_song:
                ydl.process_ie_result(song, download=False, extra_info={'playlist': 'fixture'})
                follow_song.assert_not_called()

    def test_counting_rules(self):
        cases = {
            '黑鬼吃西瓜': 5, '你全家死完': 5,
            'niga n.i.g.a': 2, 'niga niga': 2,
            '黑鬼 https://example.com/nigga': 1,
            'https://example.com/nigga': 0, 'n.i.g.a': 1,
            'n i g a': 0, 'nigabyte': 0, 'ＮＩＧＡ': 1,
            '黑鬼、黑鬼吃西瓜': 6, '': 0,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(count_words(text), expected)

    def test_atomic_save_retains_previous_on_failure(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'responses.json'
            write_json_atomic(path, {'old': 'kept'})
            with patch('bot_utils.os.replace', side_effect=OSError('disk error')):
                with self.assertRaises(OSError):
                    write_json_atomic(path, {'new': 'value'})
            self.assertEqual(json.loads(path.read_text()), {'old': 'kept'})
            self.assertEqual(len(list(Path(directory).iterdir())), 1)

    def test_legacy_count_validation(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'counts.json'
            path.write_text('{"123": 2147499547}', encoding='utf-8')
            self.assertEqual(read_counts(path), [(123, 2147499547)])
            for invalid in ('{"123": true}', '{"123": -1}', '{"123": 9223372036854775808}'):
                path.write_text(invalid, encoding='utf-8')
                with self.assertRaises(ValueError):
                    read_counts(path)

    def test_opus_headers_are_not_audio(self):
        source = object.__new__(CheckedOpusAudio)
        source.pending_packet = None
        source.packets_read = 0
        with patch.object(discord.FFmpegOpusAudio, 'read', side_effect=[b'OpusHead', b'OpusTags', b'']), \
             patch.object(discord.FFmpegOpusAudio, 'cleanup'):
            with self.assertRaises(RuntimeError):
                source.read()
            del source

    def test_primed_audio_is_delivered_once(self):
        source = object.__new__(CheckedOpusAudio)
        source.pending_packet = b'first'
        source.packets_read = 1
        with patch.object(discord.FFmpegOpusAudio, 'read', return_value=b'second') as read, \
             patch.object(discord.FFmpegOpusAudio, 'cleanup'):
            self.assertEqual(source.read(), b'first')
            read.assert_not_called()
            self.assertEqual(source.read(), b'second')
            del source


class AsyncChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Music state tests use fake packets; test the real buffer separately above.
        patcher = patch('cogs.music.BufferedOpusAudio', side_effect=lambda raw: raw)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_detection_changes_persist_and_remove_last_channel_disables(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'channels.json'
            settings = DetectionSettings(path)
            self.assertTrue(await settings.set_enabled(10, 20, True))
            self.assertFalse(await settings.set_enabled(10, 20, True))
            self.assertTrue(DetectionSettings(path).allows(10, 20))
            self.assertTrue(await settings.set_enabled(10, 20, False))
            self.assertFalse(DetectionSettings(path).allows(10, 20))
            self.assertEqual(DetectionSettings(path).enabled_channels(10), [])

    async def test_detection_concurrent_changes_keep_both_channels(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'channels.json'
            settings = DetectionSettings(path)
            await asyncio.gather(settings.set_enabled(10, 20, True), settings.set_enabled(10, 21, True))
            self.assertEqual(DetectionSettings(path).enabled_channels(10), [20, 21])

    async def test_detection_save_failure_retains_previous_memory_and_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'channels.json'
            settings = DetectionSettings(path)
            await settings.set_enabled(10, 20, True)
            with patch('detection_settings.write_json_atomic', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    await settings.set_enabled(10, 21, True)
            self.assertEqual(settings.enabled_channels(10), [20])
            self.assertEqual(DetectionSettings(path).enabled_channels(10), [20])

    async def test_both_keyword_listeners_skip_unconfigured_channels(self):
        with TemporaryDirectory() as directory:
            settings = DetectionSettings(Path(directory) / 'channels.json')
            await settings.set_enabled(10, 20, True)
            db = SimpleNamespace(fetchval=AsyncMock(return_value=10))
            bot = SimpleNamespace(db=db, detection_settings=settings)
            responses = ResponseManager(bot, Path(directory) / 'responses.json')
            counter = WordCounter(bot)
            message = SimpleNamespace(guild=SimpleNamespace(id=10),
                                      author=SimpleNamespace(bot=False, id=123, mention='user'),
                                      content='全對 黑鬼', channel=SimpleNamespace(id=21, send=AsyncMock()))
            await responses.on_message(message)
            await counter.on_message(message)
            message.channel.send.assert_not_called()
            db.fetchval.assert_not_called()
            message.channel.id = 20
            await responses.on_message(message)
            await counter.on_message(message)
            self.assertEqual(message.channel.send.await_count, 2)
            db.fetchval.assert_awaited_once()
            await settings.set_enabled(10, 20, False)
            message.channel.send.reset_mock()
            db.fetchval.reset_mock()
            await responses.on_message(message)
            await counter.on_message(message)
            message.channel.send.assert_not_called()
            db.fetchval.assert_not_called()

    async def test_detection_commands_require_owner(self):
        from cogs.detection import DetectionChannels
        event = interaction(client=SimpleNamespace(is_owner=AsyncMock(return_value=False)), user=object())
        for command in (DetectionChannels.add, DetectionChannels.remove, DetectionChannels.list_channels):
            self.assertEqual(len(command.checks), 1)
            with self.assertRaises(app_commands.CheckFailure):
                await command.checks[0](event)

    async def test_detection_command_defaults_to_current_channel(self):
        from cogs.detection import DetectionChannels
        with TemporaryDirectory() as directory:
            settings = DetectionSettings(Path(directory) / 'channels.json')
            cog = DetectionChannels(SimpleNamespace(detection_settings=settings))
            channel = Mock(spec=discord.TextChannel)
            channel.id, channel.guild, channel.mention = 20, SimpleNamespace(id=10), '<#20>'
            event = interaction(guild=channel.guild)
            event.channel = channel
            await DetectionChannels.add.callback(cog, event, None)
            self.assertTrue(settings.allows(10, 20))
            event.followup.send.assert_awaited_once()

    async def test_detection_command_rejects_other_guild(self):
        from cogs.detection import DetectionChannels
        with TemporaryDirectory() as directory:
            settings = DetectionSettings(Path(directory) / 'channels.json')
            cog = DetectionChannels(SimpleNamespace(detection_settings=settings))
            channel = Mock(spec=discord.TextChannel)
            channel.id, channel.guild = 20, SimpleNamespace(id=11)
            event = interaction(guild=SimpleNamespace(id=10))
            await DetectionChannels.add.callback(cog, event, channel)
            self.assertFalse(settings.enabled_channels(10))
            self.assertFalse(settings.path.exists())
            event.response.send_message.assert_awaited_once()

    async def test_owner_checks_reject_nonowner_and_allow_owner(self):
        bot = main.MyBot()
        try:
            commands = [bot.tree.get_command(name) for name in ('sync', 'reload')]
            self.assertFalse(hasattr(ResponseManager, 'del_msg'))
            client = SimpleNamespace(is_owner=AsyncMock(return_value=False))
            event = interaction(client=client, user=object())
            for command in commands:
                self.assertEqual(len(command.checks), 1)
                with self.assertRaises(app_commands.CheckFailure):
                    await command.checks[0](event)
            client.is_owner.return_value = True
            self.assertTrue(await owner_check(event))
        finally:
            await bot.close()

    async def test_responses_ignore_other_bots(self):
        with TemporaryDirectory() as directory:
            cog = ResponseManager(SimpleNamespace(), Path(directory) / 'responses.json')
            message = SimpleNamespace(author=SimpleNamespace(bot=True), content='全對',
                                      channel=SimpleNamespace(send=AsyncMock()))
            await cog.on_message(message)
            message.channel.send.assert_not_called()

    async def test_deleted_response_survives_reload(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'responses.json'
            cog = ResponseManager(SimpleNamespace(), path)
            await cog.rules.change('global', 'delete', keyword='全對')
            self.assertNotIn('全對', ResponseManager(SimpleNamespace(), path).responses)

    async def test_response_save_failure_retains_memory(self):
        with TemporaryDirectory() as directory:
            cog = ResponseManager(SimpleNamespace(), Path(directory) / 'responses.json')
            with patch('rule_settings.write_json_atomic', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    await cog.rules.change('global', 'delete', keyword='全對')
            self.assertIn('全對', cog.responses)

    async def test_counter_keeps_text_with_attachment(self):
        db = SimpleNamespace(fetchval=AsyncMock(return_value=10))
        cog = WordCounter(SimpleNamespace(db=db, detection_settings=SimpleNamespace(allows=lambda g, c: True)))
        message = SimpleNamespace(author=SimpleNamespace(bot=False, id=1, mention='test'),
                                  content='黑鬼 https://example.com', attachments=[object()],
                                  channel=SimpleNamespace(id=1, send=AsyncMock()), guild=SimpleNamespace(id=1))
        await cog.on_message(message)
        self.assertEqual(db.fetchval.call_args.args[2], 1)

    async def test_database_outage_is_reported_and_throttled(self):
        cog = WordCounter(SimpleNamespace(db=None, detection_settings=SimpleNamespace(allows=lambda g, c: True)))
        message = SimpleNamespace(author=SimpleNamespace(bot=False), content='黑鬼',
                                  channel=SimpleNamespace(id=1, send=AsyncMock()), guild=SimpleNamespace(id=1))
        with patch('cogs.counter.logger.exception'):
            await cog.on_message(message)
            await cog.on_message(message)
        message.channel.send.assert_awaited_once()

    async def test_concurrent_music_keeps_second_track(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        first = ('https://example.com/1', 'first', None)
        second = ('https://example.com/2', 'second', None)
        cog.get_queue(1).extend([first, second])
        source = Mock(read=Mock(return_value=b'audio'))
        with patch('cogs.music.extract_info', return_value={'url': 'https://example.com/audio'}), \
             patch('cogs.music.CheckedOpusAudio', return_value=source):
            await asyncio.gather(cog.play_next(ctx), cog.play_next(ctx))
        voice.play.assert_called_once()
        self.assertEqual(list(cog.get_queue(1)), [second])
        self.assertEqual(cog.current_track[1], first)
        for view in cog.views.values():
            view.stop()

    async def test_stop_invalidates_extraction_and_old_callback(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        cog.get_queue(1).append(('https://example.com/old', 'old', None))
        entered, released = asyncio.Event(), asyncio.Event()
        async def wait_for_extract(*args, **kwargs):
            entered.set()
            await released.wait()
            return {'url': 'https://example.com/audio'}
        with patch('cogs.music.asyncio.to_thread', side_effect=wait_for_extract), \
             patch('cogs.music.CheckedOpusAudio') as source:
            task = asyncio.create_task(cog.play_next(ctx))
            await entered.wait()
            await cog.clear_queue(ctx.guild)
            # Emulate a new connection and new pending track before old extraction finishes.
            state['connected'] = True
            fresh = ('https://example.com/new', 'new', None)
            cog.get_queue(1).append(fresh)
            released.set()
            await task
            await cog.playback_finished(ctx, 0, 1, RuntimeError('old error'))
        source.assert_not_called()
        voice.play.assert_not_called()
        self.assertEqual(list(cog.get_queue(1)), [fresh])

    async def test_failed_track_skips_iteratively(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        bad = ('https://example.com/bad', 'bad', None)
        good = ('https://example.com/good', 'good', None)
        cog.get_queue(1).extend([bad, good])
        with patch('cogs.music.extract_info', side_effect=[RuntimeError('403'), {'url': 'audio'}]), \
             patch('cogs.music.CheckedOpusAudio', return_value=Mock(read=Mock(return_value=b'audio'))), \
             patch('cogs.music.logger.exception'):
            await cog.play_next(ctx)
        self.assertEqual(cog.current_track[1], good)
        voice.play.assert_called_once()
        for view in cog.views.values():
            view.stop()

    async def test_old_panel_cannot_stop_new_track(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        cog.playback_ids[1] = 2
        result = await cog.clear_queue(ctx.guild, expected_session=0, expected_playback_id=1)
        self.assertFalse(result)
        voice.disconnect.assert_not_awaited()

    async def test_panel_requires_same_voice_channel(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        cog.playback_ids[1] = 1
        view = MusicControlView(cog, ctx, 0, 1)
        event = interaction(guild=ctx.guild, user=SimpleNamespace(voice=None))
        self.assertFalse(await view.interaction_check(event))
        event.response.send_message.assert_awaited_once()
        view.stop()

    async def test_unload_stops_voice_and_invalidates_state(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        cog.get_queue(1).append(('url', 'title', None))
        cog.current_track[1] = ('url', 'title', None)
        cog.loops[1] = True
        await cog.cog_unload()
        voice.disconnect.assert_awaited_once()
        self.assertTrue(cog.closed)
        self.assertFalse(cog.current_track)
        self.assertFalse(cog.loops)

    async def test_completion_advances_and_duplicate_callback_is_ignored(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        first = ('https://example.com/1', 'first', None)
        second = ('https://example.com/2', 'second', None)
        cog.get_queue(1).extend([first, second])
        with patch('cogs.music.extract_info', return_value={'url': 'audio'}), \
             patch('cogs.music.CheckedOpusAudio', side_effect=lambda *a, **kw: Mock(read=Mock(return_value=b'audio'))):
            await cog.play_next(ctx)
            previous_id = cog.playback_ids[1]
            state['playing'] = False
            await cog.playback_finished(ctx, 0, previous_id, None)
            self.assertEqual(cog.current_track[1], second)
            self.assertNotEqual(cog.playback_ids[1], previous_id)
            await cog.playback_finished(ctx, 0, previous_id, RuntimeError('stale'))
        self.assertEqual(cog.current_track[1], second)
        self.assertEqual(voice.play.call_count, 2)
        for view in cog.views.values():
            view.stop()

    async def test_single_song_loop_and_skip(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        first, second = ('http://first', 'first', None), ('http://second', 'second', None)
        cog.get_queue(1).extend([first, second])
        cog.loops[1] = True
        with patch('cogs.music.extract_info', return_value={'url': 'audio'}), \
             patch('cogs.music.CheckedOpusAudio', side_effect=lambda *a, **kw: Mock(read=Mock(return_value=b'audio'))):
            await cog.play_next(ctx)
            state['playing'] = False
            await cog.playback_finished(ctx, 0, cog.playback_ids[1], None)
            self.assertEqual(cog.current_track[1], first)
            self.assertEqual(list(cog.get_queue(1)), [second])
            cog.current_track.pop(1)
            state['playing'] = False
            await cog.playback_finished(ctx, 0, cog.playback_ids[1], None)
            self.assertEqual(cog.current_track[1], second)
        for view in cog.views.values():
            view.stop()

    async def test_unload_cancels_pending_audio_preflight(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        cog.get_queue(1).append(('http://example.com', 'title', None))
        source = Mock()
        entered = asyncio.Event()
        async def worker(function, *args):
            if function is source.read:
                entered.set()
                await asyncio.Event().wait()
            return {'url': 'audio'}
        with patch('cogs.music.asyncio.to_thread', side_effect=worker), \
             patch('cogs.music.CheckedOpusAudio', return_value=source):
            task = asyncio.create_task(cog.play_next(ctx))
            await entered.wait()
            await cog.cog_unload()
        self.assertTrue(task.cancelled())
        source.cleanup.assert_called_once()
        voice.play.assert_not_called()

    async def test_offline_extension_load_and_reload(self):
        global Music, MusicControlView, CheckedOpusAudio, ResponseManager
        global WordCounter, LeaderboardView, count_words
        bot = main.MyBot()
        try:
            for name in bot.cog_names():
                await bot.load_extension(name)
            self.assertEqual(set(bot.cogs), {'Music', 'WordCounter', 'ResponseManager', 'DetectionChannels'})
            self.assertEqual(set(bot.extensions), {'cogs.music', 'cogs.counter', 'cogs.responses', 'cogs.detection'})
            result = await bot.reload_all_cogs()
            self.assertTrue(all(result.values()))
            for name in ('sync', 'reload'):
                self.assertEqual(len(bot.tree.get_command(name).checks), 1)
            self.assertIsNone(bot.tree.get_command('del_msg'))
        finally:
            await bot.close()
            # Bot.close unloads extensions from sys.modules. Refresh references
            # so later mocks target the same module as each class's globals.
            from cogs.music import Music, MusicControlView, CheckedOpusAudio
            from cogs.responses import ResponseManager
            from cogs.counter import WordCounter, LeaderboardView, count_words

    async def test_leaderboard_defers_before_fetch(self):
        event = interaction()
        async def fetch(*args):
            event.response.defer.assert_awaited_once()
            return [{'user_id': 123, 'count': 99}]
        view = LeaderboardView(SimpleNamespace(db=SimpleNamespace(fetch=fetch)))
        await view.change_page(event, 1)
        self.assertEqual(view.page, 2)
        event.edit_original_response.assert_awaited_once()
        view.stop()

    async def test_failed_leaderboard_does_not_change_page(self):
        event = interaction()
        view = LeaderboardView(SimpleNamespace(db=SimpleNamespace(fetch=AsyncMock(side_effect=OSError()))))
        with patch('cogs.counter.logger.exception'):
            await view.change_page(event, 1)
        self.assertEqual(view.page, 1)
        event.followup.send.assert_awaited_once()
        view.stop()

    async def test_terminal_eof_exits_once(self):
        bot = main.MyBot()
        try:
            with patch.object(bot, 'wait_until_ready', new=AsyncMock()), \
                 patch.object(main.aioconsole, 'ainput', new=AsyncMock(side_effect=EOFError())) as read:
                await bot.terminal_input()
            read.assert_awaited_once()
        finally:
            await bot.close()

    async def test_reload_reports_failure(self):
        bot = main.MyBot()
        try:
            with patch.object(bot, 'cog_names', return_value=['cogs.counter']), \
                 patch.object(bot, 'load_extension', new=AsyncMock(side_effect=RuntimeError())), \
                 patch.object(main.logger, 'exception'):
                result = await bot.reload_all_cogs()
            self.assertEqual(result, {'cogs.counter': False})
            self.assertIn('cogs.counter', main.format_reload(result))
        finally:
            await bot.close()

    async def test_close_cancels_tasks_and_closes_pool(self):
        bot = main.MyBot()
        pool = SimpleNamespace(close=AsyncMock(), terminate=Mock())
        bot.db = pool
        bot.terminal_task = asyncio.create_task(asyncio.sleep(100))
        bot.database_task = asyncio.create_task(asyncio.sleep(100))
        await bot.close()
        self.assertTrue(bot.terminal_task.cancelled())
        self.assertTrue(bot.database_task.cancelled())
        pool.close.assert_awaited_once()

    async def test_database_setup_failure_terminates_unusable_pool(self):
        bot = main.MyBot()
        pool = SimpleNamespace(fetch=AsyncMock(side_effect=RuntimeError('missing schema')), terminate=Mock())
        try:
            with patch('main.asyncpg.create_pool', new=AsyncMock(return_value=pool)), \
                 patch.object(main.logger, 'exception'):
                await bot.connect_database()
            self.assertIsNone(bot.db)
            pool.terminate.assert_called_once()
        finally:
            await bot.close()

    async def test_stop_during_connect_cancels_original_request(self):
        bot, ctx, voice, state = context()
        cog = Music(bot)
        channel = voice.channel = SimpleNamespace(
            permissions_for=lambda member: SimpleNamespace(connect=True, speak=True)
        )
        ctx.author.voice.channel = channel
        ctx.guild.me = SimpleNamespace(voice=None)
        ctx.guild.voice_client = None
        entered, release = asyncio.Event(), asyncio.Event()
        async def connect(**kwargs):
            entered.set()
            await release.wait()
            ctx.guild.voice_client = voice
            return voice
        channel.connect = connect
        with patch('cogs.music.extract_info') as extract:
            request = asyncio.create_task(cog.play_request(ctx, 'old song'))
            await entered.wait()
            stop = asyncio.create_task(cog.clear_queue(ctx.guild))
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(request, stop)
        extract.assert_not_called()
        voice.disconnect.assert_awaited_once()


if __name__ == '__main__':
    from yt_dlp import YoutubeDL
    with patch.object(YoutubeDL, 'extract_info', side_effect=AssertionError('Real extraction forbidden offline')), \
         patch('subprocess.Popen', side_effect=AssertionError('Real process forbidden offline')):
        unittest.main(verbosity=2)
