import os
import logging

# Logging configuration
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.DEBUG,
)
logger = logging.getLogger(__name__)

# Environment configuration
API_ID = int(os.getenv('TG_API_ID', '26924046'))
API_HASH = os.getenv('TG_API_HASH', '4c6ef4cee5e129b7a674de156e2bcc15')
BOT_TOKEN = os.getenv('BOT_TOKEN', '7618405088:AAEikRuG-UXaLYqcrqGjgxf5k4V23U9kcAA')
ADMIN_IDS = [int(x) for x in os.getenv('ADMIN_IDS', '985612253').split(',') if x]

# Database
DB_PATH = 'accounts.db'

# Telegram TDLib path (Termux)
TDLIB_PATH = os.path.join(os.environ.get('PREFIX', ''), 'lib', 'libtdjson.so')

# General settings
SESSION_TIMEOUT = 60  # seconds
PAGE_SIZE = 5  # number of accounts per page

# Encryption configuration
PASSPHRASE = os.getenv('ENCRYPTION_PASSPHRASE', 'default_pass').encode()
SALT = os.getenv('ENCRYPTION_SALT', 'default_salt').encode()
