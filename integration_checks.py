"""Temporary PostgreSQL and local FFmpeg checks; never connects to Discord."""
import asyncio
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dotenv import load_dotenv

from bot_utils import BASE_DIR
from cogs.music import BufferedOpusAudio, CheckedOpusAudio, FFMPEG_OPTIONS, STREAM_OPTIONS, extract_info, ffmpeg_audio_options
from upgrade_counts import column_type, connect, upgrade


async def check_database_upgrade():
    connection = await connect()
    try:
        # A session-local table shadows the live table. No live counts are read/written.
        await connection.execute('CREATE TEMP TABLE nword_stats (user_id BIGINT PRIMARY KEY, count INTEGER NOT NULL)')
        await connection.execute('INSERT INTO nword_stats VALUES (123, 2147483647)')
        with TemporaryDirectory() as directory:
            backup = Path(directory) / 'counts.json'
            with patch('upgrade_counts.write_json_atomic', side_effect=OSError('simulated disk failure')):
                try:
                    await upgrade(connection, backup)
                except OSError:
                    pass
                else:
                    raise AssertionError('Backup failure should abort migration')
            assert await column_type(connection) == 'integer'
            assert await upgrade(connection, backup)
            assert await connection.fetchval('SELECT count FROM nword_stats WHERE user_id=123') == 2147483647
            await connection.execute('UPDATE nword_stats SET count = count + 1 WHERE user_id=123')
            assert await connection.fetchval('SELECT count FROM nword_stats WHERE user_id=123') == 2147483648
            assert not await upgrade(connection, backup)
        print('Temporary PostgreSQL: rollback on failed backup; preserved values; BIGINT boundary; repeat-safe: OK')
    finally:
        await connection.close()


def check_local_ffmpeg():
    # Local generated tone: proves header filtering/preflight/stderr handling without YouTube.
    executable = os.getenv('FFMPEG_PATH') or 'ffmpeg'
    raw = CheckedOpusAudio('sine=frequency=440:duration=1', executable=executable,
                           before_options='-f lavfi', options=ffmpeg_audio_options())
    source = BufferedOpusAudio(raw)
    try:
        source.pending_packet = source.read()
        packets = [source.read() for _ in range(10)]
        assert all(packet and not packet.startswith((b'OpusHead', b'OpusTags')) for packet in packets)
        import discord
        decoder = discord.opus.Decoder()
        assert all(decoder.packet_get_nb_frames(packet) * decoder.packet_get_samples_per_frame(packet) == 960
                   for packet in packets)
        if os.name == 'nt' and os.getenv('MUSIC_FFMPEG_PRIORITY', 'above_normal') == 'above_normal':
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.GetPriorityClass.argtypes = [wintypes.HANDLE]
            kernel.GetPriorityClass.restype = wintypes.DWORD
            assert kernel.GetPriorityClass(int(raw._process._handle)) == 0x00008000
        print('Local FFmpeg: buffering, 20 ms Opus packets, AboveNormal priority: OK')
    finally:
        source.cleanup()


def check_youtube():
    import shlex
    info = extract_info('https://www.youtube.com/watch?v=X7U2ewsLzyM', STREAM_OPTIONS)
    options = dict(FFMPEG_OPTIONS)
    options['options'] = ffmpeg_audio_options()
    headers = ''.join(f'{key}: {value}\r\n' for key, value in info.get('http_headers', {}).items()
                      if '\r' not in str(key) + str(value) and '\n' not in str(key) + str(value))
    if headers:
        options['before_options'] += ' -headers ' + shlex.quote(headers)
    source = BufferedOpusAudio(CheckedOpusAudio(
        info['url'], executable=os.getenv('FFMPEG_PATH') or 'ffmpeg', **options
    ))
    try:
        source.pending_packet = source.read()
        import discord
        decoder = discord.opus.Decoder()
        latencies = []
        for _ in range(250):
            start = time.monotonic()
            packet = source.read()
            latencies.append(time.monotonic() - start)
            assert packet
            assert decoder.packet_get_nb_frames(packet) * decoder.packet_get_samples_per_frame(packet) == 960
            time.sleep(0.02)
        assert max(latencies) < 0.02
        assert source.underruns == 0
        print(f'YouTube: 250 packets over 5 seconds, all 20 ms; underruns=0; max read {max(latencies)*1000:.2f} ms: OK')
    finally:
        source.cleanup()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--youtube', action='store_true', help='Also make a real request to the previously failing song')
    args = parser.parse_args()
    load_dotenv(BASE_DIR / '.env')
    asyncio.run(check_database_upgrade())
    check_local_ffmpeg()
    if args.youtube:
        check_youtube()
