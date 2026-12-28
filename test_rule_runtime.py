"""Discord listener and dashboard checks using fake messages and temporary rules."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from cogs.counter import WordCounter
from cogs.responses import ResponseManager
from detection_settings import DetectionSettings
from rule_settings import RuleSettings
from web_ui import Dashboard


class RuntimeChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name)
        self.keywords = RuleSettings('keyword', {'cat': 1}, base / 'k.json')
        self.responses = RuleSettings('response', {'a': 'first', 'b': 'one|two'}, base / 'r.json')
        self.detection = DetectionSettings(base / 'd.json')
        self.db = SimpleNamespace(fetchval=AsyncMock(return_value=11))
        self.bot = SimpleNamespace(keyword_rules=self.keywords, response_rules=self.responses,
                                   detection_settings=self.detection, db=self.db)
        self.counter = WordCounter(self.bot)
        self.replier = ResponseManager(self.bot)

    def message(self, guild_id=1, content='cat a b'):
        return SimpleNamespace(guild=SimpleNamespace(id=guild_id),
                               author=SimpleNamespace(bot=False, id=10, mention='<@10>'),
                               channel=SimpleNamespace(id=20, send=AsyncMock()), content=content)

    async def test_listeners_use_current_guild_rules_and_one_reply(self):
        await self.detection.set_enabled(1, 20, True)
        await self.detection.set_enabled(2, 20, True)
        await self.keywords.change('override', 'add', 1, 'cat', value=5)
        await self.responses.change('override', 'disable', 1, 'a')
        message = self.message()
        with patch('cogs.responses.random.choice', return_value='two') as choose:
            await self.replier.on_message(message)
            await self.counter.on_message(message)
        choose.assert_called_once_with(['one', 'two'])
        self.assertEqual(self.db.fetchval.call_args.args[1:], (10, 5))
        self.assertEqual(message.channel.send.await_count, 2)
        second = self.message(2)
        await self.replier.on_message(second)
        await self.counter.on_message(second)
        self.assertEqual(second.channel.send.await_args_list[0].args[0], 'first')
        self.assertEqual(self.db.fetchval.call_args.args[1:], (10, 1))

    async def test_dashboard_rule_api_rejects_unknown_guild_and_rename_is_atomic(self):
        self.bot.get_guild = lambda guild_id: SimpleNamespace(id=guild_id) if guild_id == 1 else None
        dashboard = Dashboard(self.bot, asyncio.get_running_loop())
        with self.assertRaises(ValueError):
            await dashboard.dispatch('rule', {'kind': 'response', 'scope': 'custom',
                'guild_id': '2', 'operation': 'add', 'keyword': 'x', 'value': 'hello'})
        await dashboard.dispatch('rule', {'kind': 'response', 'scope': 'global',
            'operation': 'edit', 'keyword': 'a', 'new_keyword': 'new', 'value': 'changed'})
        self.assertEqual(list(self.responses.effective(1)), ['new', 'b'])
        with self.assertRaises(ValueError):
            await dashboard.dispatch('rule', {'kind': 'response', 'scope': 'global',
                'operation': 'edit', 'keyword': 'new', 'new_keyword': 'b', 'value': 'no'})
        self.assertEqual(list(self.responses.effective(1)), ['new', 'b'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
