"""Explicit count-column widening, with a verified backup before any DDL."""
import argparse
import asyncio
from datetime import datetime, timezone
import os

import asyncpg
from dotenv import load_dotenv

from bot_utils import BASE_DIR, write_json_atomic


async def column_type(connection):
    return await connection.fetchval(
        "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
        "WHERE attrelid = 'nword_stats'::regclass AND attname = 'count' AND NOT attisdropped"
    )


async def upgrade(connection, backup_path):
    async with connection.transaction():
        await connection.execute("SET LOCAL lock_timeout = '5s'")
        await connection.execute("SET LOCAL statement_timeout = '30s'")
        await connection.execute('LOCK TABLE nword_stats IN ACCESS EXCLUSIVE MODE')
        previous_type = await column_type(connection)
        if previous_type == 'bigint':
            return False
        if previous_type not in ('integer', 'smallint'):
            raise ValueError('count 欄位不是預期的整數型別，停止升級')
        rows = await connection.fetch('SELECT user_id, count FROM nword_stats ORDER BY user_id')
        snapshot = {str(row['user_id']): row['count'] for row in rows}
        await asyncio.to_thread(write_json_atomic, backup_path, snapshot)
        await connection.execute('ALTER TABLE nword_stats ALTER COLUMN count TYPE BIGINT')
        await connection.reload_schema_state()
        after = await connection.fetch('SELECT user_id, count FROM nword_stats ORDER BY user_id')
        if snapshot != {str(row['user_id']): row['count'] for row in after}:
            raise RuntimeError('升級前後的計數不一致，交易將回復')
        if await column_type(connection) != 'bigint':
            raise RuntimeError('欄位型別驗證失敗，交易將回復')
        return True


async def connect():
    load_dotenv(BASE_DIR / '.env')
    return await asyncpg.connect(
        host=os.getenv('DB_HOST', '127.0.0.1'), port=int(os.getenv('DB_PORT', '5432')),
        user=os.getenv('DB_USER', 'postgres'), password=os.getenv('DB_PASSWORD'),
        database=os.getenv('DB_NAME', 'postgres'), timeout=10, command_timeout=30,
    )


async def run(apply):
    connection = await connect()
    try:
        print('目前 count 欄位型別：', await column_type(connection))
        if not apply:
            print('未修改資料庫；加 --apply 才會備份並升級。')
            return
        timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        path = BASE_DIR / '.backups' / f'nword_stats-{timestamp}.json'
        changed = await upgrade(connection, path)
        if changed:
            print('已升級 count 為 BIGINT，所有原有計數核對一致。')
            print('備份：', path)
        else:
            print('已經是 BIGINT，沒有修改。')
    finally:
        await connection.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='備份並將 count 擴充為 BIGINT；不改計數值。')
    parser.add_argument('--apply', action='store_true')
    asyncio.run(run(parser.parse_args().apply))
