"""Explicit, transactional import of legacy counts; never invoked by the bot."""
import argparse
import asyncio
import json
import os
from pathlib import Path

import asyncpg
from dotenv import load_dotenv

from bot_utils import BASE_DIR


def read_counts(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('計數資料必須是 JSON 字典')
    rows = []
    for user, count in data.items():
        if not isinstance(user, str) or not user.isdigit():
            raise ValueError('user_id 必須是數字字串')
        user_id = int(user)
        if type(count) is not int or count < 0 or count > 2**63 - 1 or not 0 < user_id < 2**63:
            raise ValueError('user_id／count 必須在 BIGINT 範圍內，count 不可為負數')
        rows.append((user_id, count))
    if len({user for user, _ in rows}) != len(rows):
        raise ValueError('存在重複的 user_id')
    return rows


async def apply(rows):
    load_dotenv(BASE_DIR / '.env')
    connection = await asyncpg.connect(
        user=os.getenv('DB_USER', 'postgres'), password=os.getenv('DB_PASSWORD'),
        database=os.getenv('DB_NAME', 'postgres'), host=os.getenv('DB_HOST', '127.0.0.1'),
        port=int(os.getenv('DB_PORT', '5432')), timeout=10, command_timeout=30,
    )
    try:
        async with connection.transaction():
            await connection.executemany(
                'INSERT INTO nword_stats (user_id, count) VALUES ($1, $2) '
                'ON CONFLICT (user_id) DO UPDATE '
                'SET count = GREATEST(nword_stats.count, EXCLUDED.count)', rows,
            )
    finally:
        await connection.close()


def main():
    parser = argparse.ArgumentParser(description='匯入舊 JSON：保留資料庫與 JSON 的較大計數，可安全重跑。')
    parser.add_argument('--file', type=Path, default=BASE_DIR / 'nword_counts.json')
    parser.add_argument('--apply', action='store_true', help='明確套用到 .env 設定的資料庫')
    args = parser.parse_args()
    rows = read_counts(args.file)
    if args.apply:
        asyncio.run(apply(rows))
        print(f'已匯入 {len(rows)} 位使用者；原有較大計數保持不變。')
    else:
        print(f'驗證成功：{len(rows)} 位使用者。未連線或修改資料庫；加 --apply 才會套用。')


if __name__ == '__main__':
    main()
