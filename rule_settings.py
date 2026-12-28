"""Versioned global and guild rule storage shared by counting and replies."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import shutil
import unicodedata

from bot_utils import BASE_DIR, write_json_atomic


def identity(name):
    if not isinstance(name, str) or not 1 <= len(name) <= 100 or not name.strip():
        raise ValueError('關鍵字須為 1～100 個非空白字元')
    return unicodedata.normalize('NFKC', name).casefold()


class RuleSettings:
    def __init__(self, kind, defaults, path=None, legacy_path=None):
        if kind not in ('keyword', 'response'):
            raise ValueError('未知規則類型')
        self.kind = kind
        self.path = Path(path or BASE_DIR / (kind + '_rules.json'))
        self.lock = asyncio.Lock()
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding='utf-8'))
            self._validate(self.data)
        else:
            source = dict(defaults)
            legacy = Path(legacy_path) if legacy_path else None
            if legacy and legacy.exists():
                source = json.loads(legacy.read_text(encoding='utf-8'))
                if not isinstance(source, dict):
                    raise ValueError('舊版自動回覆格式錯誤')
            self.data = {'version': 1, 'global': source, 'guilds': {}}
            self._validate(self.data)
            # Preserve the exact legacy file before creating the new format.
            if legacy and legacy.exists():
                backup = legacy.with_name(legacy.name + '.pre-rules.bak')
                if not backup.exists():
                    shutil.copy2(legacy, backup)
            else:
                backup = self.path.with_name(self.path.name + '.defaults.bak')
                if not backup.exists():
                    write_json_atomic(backup, self.data)
            write_json_atomic(self.path, self.data)

    def _value(self, value):
        if self.kind == 'keyword':
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1_000_000:
                raise ValueError('權重須為 1～1,000,000 的整數')
        elif not isinstance(value, str) or not value.strip() or len(value) > 2000:
            raise ValueError('回覆須為 1～2000 個非空白字元')

    def _validate(self, data):
        if not isinstance(data, dict) or set(data) != {'version', 'global', 'guilds'} or data['version'] != 1:
            raise ValueError('規則檔版本或格式錯誤')
        if not isinstance(data['global'], dict) or not isinstance(data['guilds'], dict):
            raise ValueError('規則清單格式錯誤')
        def check_map(mapping, nullable=False):
            if not isinstance(mapping, dict):
                raise ValueError('規則清單格式錯誤')
            seen = set()
            for name, value in mapping.items():
                key = identity(name)
                if key in seen:
                    raise ValueError('正規化後重複的關鍵字')
                seen.add(key)
                if value is not None or not nullable:
                    self._value(value)
            return seen
        global_names = check_map(data['global'])
        for guild_id, guild in data['guilds'].items():
            if not isinstance(guild_id, str) or not guild_id.isdecimal() or not isinstance(guild, dict) or set(guild) != {'custom', 'overrides'}:
                raise ValueError('伺服器規則格式錯誤')
            custom = check_map(guild['custom'])
            overrides = check_map(guild['overrides'], True)
            if (custom & global_names or custom & overrides or not overrides <= global_names
                    or not set(guild['overrides']) <= set(data['global'])):
                raise ValueError('伺服器規則名稱衝突')

    def _find(self, mapping, name):
        key = identity(name)
        return next((item for item in mapping if identity(item) == key), None)

    def sections(self, guild_id):
        guild = self.data['guilds'].get(str(guild_id), {'custom': {}, 'overrides': {}})
        overrides = guild['overrides']
        return {'global': dict(self.data['global']), 'custom': dict(guild['custom']),
                'overrides': [{'keyword': name, 'original': value, 'value': overrides[name]}
                              for name, value in self.data['global'].items() if name in overrides]}

    def effective(self, guild_id=None):
        guild = self.data['guilds'].get(str(guild_id), {'custom': {}, 'overrides': {}})
        result = {name: guild['overrides'].get(name, value)
                  for name, value in self.data['global'].items()}
        result = {name: value for name, value in result.items() if value is not None}
        result.update(guild['custom'])
        return result

    async def change(self, scope, operation, guild_id=None, keyword=None, new_keyword=None, value=None):
        if scope not in ('global', 'custom', 'override') or operation not in ('add', 'edit', 'delete', 'disable', 'restore'):
            raise ValueError('無效的規則操作')
        if scope != 'global' and (guild_id is None or not str(guild_id).isdecimal()):
            raise ValueError('請選擇伺服器')
        async with self.lock:
            updated = deepcopy(self.data)
            global_rules = updated['global']
            guild = None
            if scope != 'global':
                guild = updated['guilds'].setdefault(str(guild_id), {'custom': {}, 'overrides': {}})
            mapping = global_rules if scope == 'global' else guild['custom' if scope == 'custom' else 'overrides']
            if operation == 'add':
                name = new_keyword if new_keyword is not None else keyword
                identity(name)
                if self._find(mapping, name) or (scope == 'custom' and self._find(global_rules, name)):
                    raise ValueError('關鍵字名稱衝突')
                if scope == 'override':
                    name = self._find(global_rules, name)
                    if name is None:
                        raise ValueError('找不到全域關鍵字')
                self._value(value)
                mapping[name] = value
                if scope == 'global':
                    for entry in updated['guilds'].values():
                        old = self._find(entry['custom'], name)
                        if old is not None:
                            entry['overrides'][name] = entry['custom'].pop(old)
            elif operation == 'edit':
                old = self._find(mapping, keyword)
                if old is None:
                    raise ValueError('找不到關鍵字')
                name = new_keyword if new_keyword is not None else old
                identity(name)
                duplicate = self._find(mapping, name)
                if duplicate is not None and duplicate != old:
                    raise ValueError('關鍵字名稱衝突')
                if scope == 'custom' and self._find(global_rules, name):
                    raise ValueError('關鍵字名稱衝突')
                if scope == 'override' and name != old:
                    raise ValueError('覆寫規則名稱須與全域相同')
                if scope == 'global' and name != old:
                    for entry in updated['guilds'].values():
                        if self._find(entry['custom'], name):
                            raise ValueError('關鍵字名稱衝突')
                self._value(value)
                # Dict insertion order is the matching priority for responses.
                mapping_copy = {name if key == old else key: value if key == old else existing
                                for key, existing in mapping.items()}
                mapping.clear(); mapping.update(mapping_copy)
                if scope == 'global' and name != old:
                    for entry in updated['guilds'].values():
                        entry['overrides'] = {name if key == old else key: existing
                                              for key, existing in entry['overrides'].items()}
            elif operation == 'disable':
                if scope != 'override':
                    raise ValueError('僅全域覆寫可停用')
                name = self._find(global_rules, keyword)
                if name is None:
                    raise ValueError('找不到全域關鍵字')
                mapping[name] = None
            elif operation == 'restore':
                if scope != 'override':
                    raise ValueError('僅覆寫規則可恢復預設')
                name = self._find(mapping, keyword)
                if name is None:
                    raise ValueError('找不到覆寫規則')
                del mapping[name]
            else:
                name = self._find(mapping, keyword)
                if name is None:
                    raise ValueError('找不到關鍵字')
                del mapping[name]
                if scope == 'global':
                    for entry in updated['guilds'].values():
                        entry['overrides'].pop(name, None)
            self._validate(updated)
            await asyncio.to_thread(write_json_atomic, self.path, updated)
            self.data = updated
            return self.sections(guild_id)
