"""One persisted per-guild allowlist shared by keyword listeners."""
import asyncio
import json
from pathlib import Path

from bot_utils import BASE_DIR, write_json_atomic


def snowflake(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError('頻道與伺服器 ID 必須是正整數')
    if isinstance(value, str) and not value.isdecimal():
        raise ValueError('頻道與伺服器 ID 必須是正整數')
    number = int(value)
    if not 0 < number < 2**64:
        raise ValueError('Discord ID 超出範圍')
    return number


class DetectionSettings:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else BASE_DIR / 'detection_channels.json'
        self.lock = asyncio.Lock()
        self.channels = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                raise ValueError('detection_channels.json 必須是伺服器 ID 對應頻道 ID 清單的字典')
            for guild, channels in data.items():
                if not isinstance(channels, list):
                    raise ValueError('每個伺服器的頻道設定必須是清單')
                guild_id = snowflake(guild)
                if guild_id in self.channels:
                    raise ValueError('設定含重複的伺服器 ID')
                self.channels[guild_id] = frozenset(snowflake(channel) for channel in channels)

    def allows(self, guild_id, channel_id):
        return channel_id in self.channels.get(guild_id, ())

    def enabled_channels(self, guild_id):
        return sorted(self.channels.get(guild_id, ()))

    async def set_enabled(self, guild_id, channel_id, enabled):
        guild_id, channel_id = snowflake(guild_id), snowflake(channel_id)
        async with self.lock:
            channels = set(self.channels.get(guild_id, ()))
            if (channel_id in channels) == enabled:
                return False
            if enabled:
                channels.add(channel_id)
            else:
                channels.discard(channel_id)
            updated = dict(self.channels)
            if channels:
                updated[guild_id] = frozenset(channels)
            else:
                updated.pop(guild_id, None)
            data = {str(guild): [str(channel) for channel in sorted(values)]
                    for guild, values in sorted(updated.items())}
            # Publish to listeners only after durable save succeeds.
            await asyncio.to_thread(write_json_atomic, self.path, data)
            self.channels = updated
            return True


def keyword_detection_enabled(bot, message):
    guild = getattr(message, 'guild', None)
    settings = getattr(bot, 'detection_settings', None)
    return (guild is not None and settings is not None
            and settings.allows(guild.id, message.channel.id))
