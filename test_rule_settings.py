"""Offline rule tests; uses temporary files and never opens PostgreSQL."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from keyword_matching import count_words
from rule_settings import RuleSettings


class RuleChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'rules.json'

    def rules(self, kind='keyword', defaults=None, legacy=None):
        return RuleSettings(kind, defaults if defaults is not None else {'alpha': 1}, self.path, legacy)

    async def test_inheritance_isolation_disable_restore_and_restart(self):
        rules = self.rules()
        await rules.change('override', 'add', 10, 'alpha', value=5)
        await rules.change('custom', 'add', 10, 'extra', value=2)
        self.assertEqual(rules.effective(10), {'alpha': 5, 'extra': 2})
        self.assertEqual(rules.effective(11), {'alpha': 1})
        await rules.change('override', 'disable', 10, 'alpha')
        self.assertEqual(rules.effective(10), {'extra': 2})
        self.assertEqual(rules.sections(10)['overrides'][0], {'keyword': 'alpha', 'original': 1, 'value': None})
        await rules.change('override', 'restore', 10, 'alpha')
        self.assertEqual(self.rules().effective(10), {'alpha': 1, 'extra': 2})

    async def test_rename_delete_and_global_weight(self):
        rules = self.rules()
        await rules.change('override', 'add', 1, 'alpha', value=9)
        await rules.change('global', 'edit', keyword='alpha', new_keyword='beta', value=3)
        self.assertEqual(rules.effective(1), {'beta': 9})
        self.assertEqual(rules.effective(2), {'beta': 3})
        await rules.change('global', 'edit', keyword='beta', value=4)
        self.assertEqual(rules.effective(1), {'beta': 9})
        await rules.change('global', 'delete', keyword='beta')
        self.assertEqual(rules.effective(1), {})
        self.assertEqual(rules.sections(1)['overrides'], [])

    async def test_custom_conversion_and_conflicts(self):
        rules = self.rules()
        await rules.change('custom', 'add', 1, 'ＦＯＯ', value=8)
        await rules.change('global', 'add', keyword='foo', value=2)
        self.assertEqual(rules.effective(1)['foo'], 8)
        self.assertEqual(rules.effective(2)['foo'], 2)
        self.assertEqual(rules.sections(1)['custom'], {})
        await rules.change('custom', 'add', 2, 'bar', value=3)
        with self.assertRaises(ValueError):
            await rules.change('global', 'edit', keyword='foo', new_keyword='bar', value=2)
        self.assertIn('foo', rules.data['global'])
        with self.assertRaises(ValueError):
            await rules.change('custom', 'add', 2, 'ＦＯＯ', value=3)
        with self.assertRaises(ValueError):
            await rules.change('global', 'add', keyword='FOO', value=3)

    async def test_custom_rename_delete_and_override_edit(self):
        rules = self.rules()
        await rules.change('custom', 'add', 1, 'local', value=2)
        await rules.change('custom', 'edit', 1, 'local', 'renamed', 6)
        self.assertEqual(rules.effective(1), {'alpha': 1, 'renamed': 6})
        await rules.change('custom', 'delete', 1, 'renamed')
        await rules.change('override', 'add', 1, 'alpha', value=3)
        await rules.change('override', 'edit', 1, 'alpha', 'alpha', 4)
        self.assertEqual(rules.effective(1), {'alpha': 4})
        self.assertEqual(rules.effective(2), {'alpha': 1})

    async def test_response_custom_becomes_override(self):
        rules = self.rules('response', {})
        await rules.change('custom', 'add', 1, 'hello', value='local')
        await rules.change('global', 'add', keyword='hello', value='global')
        self.assertEqual(rules.effective(1), {'hello': 'local'})
        self.assertEqual(rules.effective(2), {'hello': 'global'})

    async def test_validation_and_empty_matcher(self):
        rules = self.rules(defaults={})
        self.assertEqual(count_words('anything', rules.effective(1)), 0)
        for value in (0, -1, 1_000_001, 2.5, True, '3'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await rules.change('global', 'add', keyword='test', value=value)
        for name in (' ', '', 'a' * 101):
            with self.subTest(name=name), self.assertRaises(ValueError):
                await rules.change('global', 'add', keyword=name, value=1)
        await rules.change('global', 'add', keyword='Ａ', value=1)
        with self.assertRaises(ValueError):
            await rules.change('global', 'add', keyword='a', value=1)

    async def test_matcher_long_word_special_and_url(self):
        weights = {'cat': 1, 'catdog': 5, 'a+b': 4, '黑鬼': 2}
        self.assertEqual(count_words('catdog cat c.a.t a+b 黑、鬼', weights), 13)
        self.assertEqual(count_words('https://example.com/catdog scatter', weights), 0)
        self.assertEqual(count_words('Ａ＋Ｂ', {'a+b': 4}), 4)

    async def test_response_rename_order_and_random_options(self):
        rules = self.rules('response', {'first': 'one', 'second': 'a|b'})
        await rules.change('override', 'add', 1, 'first', value='other')
        await rules.change('custom', 'add', 1, 'last', value='end')
        await rules.change('global', 'edit', keyword='first', new_keyword='renamed', value='new')
        self.assertEqual(list(rules.effective(1)), ['renamed', 'second', 'last'])
        self.assertEqual(rules.effective(1)['renamed'], 'other')
        self.assertEqual(rules.effective(1)['second'].split('|'), ['a', 'b'])
        self.assertNotIn('first', self.rules('response', {}).effective(1))
        with self.assertRaises(ValueError):
            await rules.change('global', 'edit', keyword='renamed', new_keyword='second', value='x')

    async def test_concurrent_atomic_failure_and_corruption(self):
        rules = self.rules(defaults={})
        await asyncio.gather(*(rules.change('custom', 'add', 1, f'word{i}', value=i + 1) for i in range(20)))
        self.assertEqual(len(self.rules(defaults={}).effective(1)), 20)
        previous = self.path.read_bytes()
        with patch('rule_settings.write_json_atomic', side_effect=OSError('full')):
            with self.assertRaises(OSError):
                await rules.change('global', 'add', keyword='fail', value=1)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertNotIn('fail', rules.data['global'])
        self.path.write_text('{broken', encoding='utf-8')
        with self.assertRaises(json.JSONDecodeError):
            self.rules(defaults={'replaced': 1})
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{broken')

    async def test_legacy_backup_idempotent(self):
        legacy = Path(self.directory.name) / 'auto_responses.json'
        legacy.write_text('{"old":"hello|hi"}', encoding='utf-8')
        rules = self.rules('response', {'default': 'value'}, legacy)
        self.assertEqual(rules.effective(1), {'old': 'hello|hi'})
        self.assertEqual(legacy.with_name(legacy.name + '.pre-rules.bak').read_bytes(), legacy.read_bytes())
        await rules.change('global', 'add', keyword='new', value='reply')
        self.assertIn('new', self.rules('response', {}, legacy).effective(1))
        self.assertNotIn('default', self.rules('response', {}, legacy).effective(1))


if __name__ == '__main__':
    unittest.main(verbosity=2)
