"""Read-only local deployment verification. Never print credential values."""
import asyncio
import json
import os
import time

import asyncpg
from dotenv import load_dotenv

from bot_utils import BASE_DIR


async def main():
    cache_path = BASE_DIR / '.cache'
    if cache_path.exists():
        cache = json.loads(cache_path.read_text(encoding='utf-8'))
        expires = cache.get('expires_at')
        print('Cached credential has past expiry:', isinstance(expires, (int, float)) and expires < time.time())
    load_dotenv(BASE_DIR / '.env')
    connection = None
    try:
        connection = await asyncpg.connect(
            host=os.getenv('DB_HOST', '127.0.0.1'), port=int(os.getenv('DB_PORT', '5432')),
            user=os.getenv('DB_USER', 'postgres'), password=os.getenv('DB_PASSWORD'),
            database=os.getenv('DB_NAME', 'postgres'), timeout=5, command_timeout=5,
        )
        rows = await connection.fetch(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'nword_stats' ORDER BY ordinal_position"
        )
        print('nword_stats column types:', [(row['column_name'], row['data_type']) for row in rows])
        constraints = await connection.fetch(
            "SELECT constraint_type FROM information_schema.table_constraints "
            "WHERE table_schema = current_schema() AND table_name = 'nword_stats'"
        )
        print('nword_stats constraint types:', [row['constraint_type'] for row in constraints])
    except Exception as error:
        # Class only: exception text could contain connection credentials.
        print('Database inspection unavailable:', type(error).__name__)
    finally:
        if connection is not None:
            await connection.close()


if __name__ == '__main__':
    asyncio.run(main())
