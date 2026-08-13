"""Static configuration for the Avito search engine: file paths, defaults,
regexes and other values that never change at runtime.

Nothing in here imports from a sibling module — this is the bottom layer
every other module in the package can depend on safely.

A few callers (tests, mainly) monkeypatch attributes on this module at
runtime (``PROXY_LIST_PATH``, ``http``-adjacent knobs, etc.). Every other
module in this package must read these values through ``constants.NAME``
(module attribute access) rather than ``from .constants import NAME`` —
the latter copies the value at import time and stops seeing patches.
"""
from __future__ import annotations

import re
from pathlib import Path
from zoneinfo import ZoneInfo

MSK_TZ = ZoneInfo('Europe/Moscow')
DATA_DIR = Path('data/avito_market_parser')
SETTINGS_PATH = DATA_DIR / 'settings.json'
STATUS_PATH = DATA_DIR / 'status.json'
CHECKPOINT_PATH = DATA_DIR / 'checkpoint.json'
ACCOUNT_SECRETS_PATH = DATA_DIR / 'account_secrets.json'
CSV_PATH = DATA_DIR / 'avito_parser_result.csv'
XLSX_PATH = DATA_DIR / 'avito_parser_result.xlsx'
JSON_PATH = DATA_DIR / 'avito_parser_result.json'
# Avito workers use isolated HTTP/SOCKS pools. The root proxies.txt is shared
# only by ZZAP and EMEX and must never be replaced by an Avito pool.
PROXY_LIST_PATH = DATA_DIR / 'proxies.txt'
WORKING_PROXY_LIST_PATH = DATA_DIR / 'working_proxies.txt'
PROXY_QUARANTINE_PATH = DATA_DIR / 'quarantined_proxies.json'
PROXY_AUDIT_STATE_PATH = DATA_DIR / 'proxy_audit_state.json'
PROXY_QUARANTINE_TTL_SEC = 12 * 60 * 60
PROXY_AUDIT_URL = 'https://www.avito.ru/moskva_i_mo/zapchasti_i_aksessuary?q=1ZZ-FE&s=1&f=ASgBAgICAUTQtw3ShTM&cd=1'
PROXY_AUDIT_CONCURRENCY = 10
AVITO_NEW_CONDITION_FILTER = 'ASgBAgICAUTQtw3ShTM'
ALTERNATE_ARTICLE_MIN_RESULTS = 3
DEFAULT_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36'
WORKER_ID_PATTERN = re.compile(r'^account_([1-9]|1[0-9]|20)$')
MAX_WORKER_PROFILES = 20

DEFAULT_WORKER_PROFILES = [
    {
        'id': 'account_1',
        'name': 'Avito аккаунт 1',
        'enabled': True,
        'user_agent': DEFAULT_USER_AGENT,
        'proxy_pool_id': 'avito_account_1',
    },
    {
        'id': 'account_2',
        'name': 'Avito аккаунт 2',
        'enabled': False,
        'user_agent': DEFAULT_USER_AGENT,
        'proxy_pool_id': 'avito_account_2',
    },
]

DEFAULT_SETTINGS = {
    'articles': [],
    'auto_load_articles': True,
    'urls': [],
    'region': 'all',
    'category': 'zapchasti_i_aksessuary',
    'search_query': '',
    'search_url_template': 'https://www.avito.ru/{region}/{category}?q={query}',
    'sort_order': 'default',
    'pages': 1,
    'max_ads': 1500,
    'max_articles_per_run': 300,
    'free_max_articles_per_run': 0,
    'max_ads_per_article': 5,
    'price_median_filter_enabled': True,
    'price_median_min_count': 3,
    'price_median_low_factor': 2.0,
    'price_median_high_factor': 5.0,
    'only_new_condition': True,
    'resume_from_checkpoint': True,
    'strict_article_match': True,
    'min_price': '',
    'max_price': '',
    'whitelist_words': [],
    'stop_words': [],
    'seller_blacklist': [],
    'max_age_days': '',
    'ignore_reserved': True,
    'ignore_promoted': True,
    'parse_views': False,
    'parse_phone': False,
    'min_delay_sec': 40.0,
    'max_delay_sec': 50.0,
    'pause_after_requests': 25,
    'pause_after_sec': 120.0,
    'long_pause_after_requests': 500,
    'long_pause_after_sec': 600.0,
    'timeout_sec': 35.0,
    'retries': 2,
    'concurrency': 1,
    'proxy_url': '',
    'use_proxy_pool': True,
    'proxy_audit_batch_size': 30,
    'proxy_max_requests_per_run': 500,
    'proxy_cooldown_sec': 3600.0,
    'proxy_quarantine_first_sec': 5400.0,
    'proxy_quarantine_second_sec': 21600.0,
    'proxy_quarantine_third_sec': 43200.0,
    'limit_pause_after_errors': 3,
    'limit_pause_sec': 1200.0,
    'limit_pause_max_cycles': 3,
    'worker_start_stagger_sec': 20.0,
    'cookies': '',
    'worker_profiles': DEFAULT_WORKER_PROFILES,
    'save_csv': True,
    'save_xlsx': True,
    'save_json': True,
    'save_db': False,
    'notify_telegram': False,
    'notify_vk': False,
    'notification_recipients': [],
    'run_mode': 'once',
    'monitor_interval_min': 60,
    'separate_files': False,
}

OUTPUT_COLUMNS = ['source_article', 'avito_id', 'title', 'price', 'seller', 'views', 'phone', 'url', 'source_url', 'page', 'parsed_at']

_CHECKPOINT_SETTING_KEYS = (
    'articles', 'auto_load_articles', 'urls', 'region', 'category', 'search_query',
    'search_url_template', 'sort_order', 'pages', 'max_ads', 'max_articles_per_run', 'max_ads_per_article',
    'price_median_filter_enabled', 'price_median_min_count', 'price_median_low_factor', 'price_median_high_factor',
    'strict_article_match', 'only_new_condition', 'min_price', 'max_price', 'whitelist_words', 'stop_words',
    'seller_blacklist', 'max_age_days', 'ignore_reserved', 'ignore_promoted',
)

_CONFUSABLE_ARTICLE_CHARS = str.maketrans({
    'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H',
    'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'У': 'Y', 'Х': 'X',
})

MOSCOW_MO_LOCATION_SLUGS = {
    'moskva', 'moskva_i_mo', 'zelenograd', 'balashiha', 'vidnoe', 'volokolamsk',
    'voskresensk', 'dedovsk', 'dmitrov', 'dolgoprudnyy', 'domodedovo', 'dubna',
    'egorevsk', 'zhukovskiy', 'zvenigorod', 'istra', 'ivanteevka', 'kashira',
    'klin', 'kolomna', 'korolev', 'kotelniki', 'krasnogorsk', 'lobnya', 'lytkarino',
    'lyubertsy', 'mozhaysk', 'mytischi', 'naro-fominsk', 'noginsk', 'odintsovo',
    'ozery', 'orehovo-zuevo', 'pavlovskiy_posad', 'podolsk', 'protvino', 'pushkino',
    'ramenskoe', 'reutov', 'ruza', 'sergiev_posad', 'serpuhov', 'solnechnogorsk',
    'stupino', 'taldom', 'troitsk', 'fryazino', 'himki', 'chehov', 'shatura',
    'schelkovo', 'elektrogorsk', 'elektrostal', 'elektrougli', 'yubileynyy',
    'dzerzhinskiy', 'chernogolovka', 'losino-petrovskiy', 'krasnoznamensk',

    'mosrentgen', 'lesnoy_gorodok', 'malino', 'znamya_oktyabrya',
    'novoivanovskoe', 'moskva_zelenograd', 'scherbinka', 'chernoe', 'olgino',
}

BU_CONDITION_RE = re.compile(r'(?<![a-zа-я0-9])б\s*[\/.-]?\s*у(?![a-zа-я0-9])', re.I)
ANALOG_PART_RE = re.compile(r'(?<![a-zа-я])аналог(?:и|ов|ом|а)?(?![a-zа-я])', re.I)
NEW_CONDITION_RE = re.compile(r'(?<![a-zа-я])нов(?:ый|ая|ое|ые|ую|ого|ых)?(?![a-zа-я])', re.I)
