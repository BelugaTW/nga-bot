"""Compare playlist metadata without downloading audio or connecting to Discord."""
import json
from concurrent.futures import ThreadPoolExecutor

import yt_dlp
from dotenv import load_dotenv

from bot_utils import BASE_DIR
from cogs.music import YDL_OPTIONS, extraction_options

URLS = [
    'https://music.youtube.com/playlist?list=PLRS2nRJIHZIg',
    'https://music.youtube.com/playlist?list=PLRUpITKq4Rhr6VaItIHJ_4bQWQ-xN-lWp',
    'https://music.youtube.com/watch?v=nK1JGIP576s&list=PLRS2nRJIHZIg',
    'https://music.youtube.com/watch?v=TmOxWzPJYDg&list=PLRUpITKq4Rhr6VaItIHJ_4bQWQ-xN-lWp',
    'https://www.youtube.com/watch?v=IpqXGZK8PPE&list=PLJwNzYa-a1No',
]


def analyze(url):
    result = {'input': url, 'extract_flat': YDL_OPTIONS['extract_flat']}
    try:
        with yt_dlp.YoutubeDL(extraction_options(YDL_OPTIONS)) as ydl:
            info = ydl.extract_info(url, download=False)
        result.update({key: info.get(key) for key in (
            '_type', 'id', 'title', 'extractor_key', 'webpage_url', 'url', 'playlist_count', 'availability'
        )})
        result['entries'] = [
            {key: entry.get(key) for key in (
                '_type', 'id', 'title', 'url', 'webpage_url', 'ie_key', 'availability', 'duration'
            )} if entry else None for entry in info.get('entries', [])
        ]
    except Exception as error:
        result['error'] = str(error)
    return result


if __name__ == '__main__':
    load_dotenv(BASE_DIR / '.env')
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(analyze, URLS))
    (BASE_DIR / 'playlist_analysis.json').write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    for result in results:
        summary = {key: value for key, value in result.items() if key != 'entries'}
        summary['entry_count'] = len(result.get('entries', []))
        summary['first_entries'] = result.get('entries', [])[:2]
        print(json.dumps(summary, ensure_ascii=False, indent=2))
