"""Shared paths, persistence, and application-command authorization."""
import json
import os
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


async def owner_check(interaction):
    from discord import app_commands
    if not await interaction.client.is_owner(interaction.user):
        raise app_commands.CheckFailure("只有機器人擁有者可以使用這個指令。")
    return True


def owner_only():
    from discord import app_commands
    return app_commands.check(owner_check)


def write_json_atomic(path, data):
    """Keep the previous complete file if serialization or replacement fails."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
