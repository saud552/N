import os
import re
import uuid
import sqlite3
import logging
import asyncio
import time
import random
import base64
import json
import shutil
import zipfile
import io
import tempfile
import requests
import ctypes
import sys
import hashlib
from datetime import datetime
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler,
    filters, ConversationHandler, ContextTypes,
    CallbackQueryHandler
)
from Crypto.Cipher import AES
from Crypto.Protocol.KDF import PBKDF2
from Crypto.Util.Padding import pad, unpad

# ========== إعدادات التهيئة ==========
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.DEBUG  
)
logger = logging.getLogger(__name__)

# === إعدادات التطبيق ===
API_ID = int(os.getenv('TG_API_ID', '26924046'))
API_HASH = os.getenv('TG_API_HASH', '4c6ef4cee5e129b7a674de156e2bcc15')
BOT_TOKEN = os.getenv('BOT_TOKEN', '7618405088:AAEikRuG-UXaLYqcrqGjgxf5k4V23U9kcAA')
DB_PATH = 'accounts.db'
# إعادة استخدام اتصال قاعدة البيانات
db_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
db_conn.row_factory = sqlite3.Row
ADMIN_IDS = [int(x) for x in os.getenv('ADMIN_IDS', '985612253').split(',') if x]
SESSION_TIMEOUT = 60  # ثانية
PAGE_SIZE = 5  # عدد الحسابات في الصفحة الواحدة

# === تحميل مكتبة TDLib من مسار Termux الثابت ===
TDLIB_PATH = os.path.join(os.environ['PREFIX'], 'lib', 'libtdjson.so')
if not os.path.exists(TDLIB_PATH):
    logger.error(f"المكتبة غير موجودة في المسار المتوقع: {TDLIB_PATH}")
    logger.error("تأكد من أنك نسخت libtdjson.so إلى مجلد /data/data/com.termux/files/usr/lib/")
    sys.exit(1)
try:
    tdjson = ctypes.CDLL(TDLIB_PATH)
    logger.info(f"تم تحميل مكتبة TDLib من: {TDLIB_PATH}")
except OSError as e:
    logger.error(f"فشل تحميل مكتبة TDLib: {e}")
    sys.exit(1)

# تعريف دوال TDLib
tdjson.td_json_client_create.restype = ctypes.c_void_p
tdjson.td_json_client_create.argtypes = []
tdjson.td_json_client_destroy.restype = None
tdjson.td_json_client_destroy.argtypes = [ctypes.c_void_p]
tdjson.td_json_client_send.restype = None
tdjson.td_json_client_send.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
tdjson.td_json_client_receive.restype = ctypes.c_char_p
tdjson.td_json_client_receive.argtypes = [ctypes.c_void_p, ctypes.c_double]

# === تحقق من المتغيرات البيئية ===
if not all([API_ID, API_HASH, BOT_TOKEN]):
    raise ValueError("يجب تعيين المتغيرات البيئية: TG_API_ID, TG_API_HASH, BOT_TOKEN")

# === إعدادات تشفير الجلسات ===
PASSPHRASE = os.getenv('ENCRYPTION_PASSPHRASE', 'default_pass').encode()
SALT = os.getenv('ENCRYPTION_SALT', 'default_salt').encode()
KEY = None  # سيتم توليده عند أول استخدام

# === قائمة أجهزة Android ديناميكية ===
DEVICES = [
    # Samsung - أخر إصدارات
    {'device_model': 'Samsung Galaxy S25 Ultra', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'Plus Messenger 12.5.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Samsung Galaxy Z Fold 6', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'Nekogram X 12.3.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Samsung Galaxy A35 5G', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Telegram Premium 10.8.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # Google - أخر إصدارات
    {'device_model': 'Google Pixel 9 Pro', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'Telegram Android 10.9.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Google Pixel Fold 2', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'BGram 12.2.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Google Pixel 8a', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Plus Messenger 12.4.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # OnePlus - أخر إصدارات
    {'device_model': 'OnePlus 13', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'Telegram Android 10.9.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'OnePlus Open 2', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'Nekogram X 12.3.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'OnePlus Nord 4', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'BGram 12.1.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # Xiaomi/Redmi/POCO - أخر إصدارات
    {'device_model': 'Xiaomi 15 Pro', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'Telegram Android 10.9.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Redmi Note 14 Pro', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Plus Messenger 12.4.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'POCO F6', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Nekogram X 12.2.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # Realme - أخر إصدارات
    {'device_model': 'Realme GT 5 Pro', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Telegram Android 10.8.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Realme 11 Pro+', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'BGram 12.0.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # Motorola - أخر إصدارات
    {'device_model': 'Motorola Edge 40 Ultra', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Telegram Android 10.8.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Motorola Razr 50', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Plus Messenger 12.3.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # Sony - أخر إصدارات
    {'device_model': 'Sony Xperia 1 VI', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Telegram Android 10.9.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Sony Xperia 5 VI', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Nekogram X 12.2.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # Huawei - أخر إصدارات
    {'device_model': 'Huawei P60 Pro', 'system_version': 'HarmonyOS 4.0', 'app_version': 'Telegram Android 10.7.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Huawei Mate X3', 'system_version': 'HarmonyOS 4.0', 'app_version': 'Plus Messenger 12.2.0', 'lang_code': 'en', 'lang_pack': 'android'},
    # أشهر أجهزة أخرى
    {'device_model': 'Nothing Phone 3', 'system_version': 'Android 15 (SDK 35)', 'app_version': 'Telegram Android 10.9.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Asus ROG Phone 8', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Nekogram X 12.3.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Oppo Find X7', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'BGram 12.1.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Vivo X100 Pro', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Telegram Android 10.8.0', 'lang_code': 'en', 'lang_pack': 'android'},
    {'device_model': 'Google Pixel 7a', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Plus Messenger 12.3.0', 'lang_code': 'ar', 'lang_pack': 'android'},
    {'device_model': 'Samsung Galaxy A25 5G', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Telegram Android 10.7.0', 'lang_code': 'fr', 'lang_pack': 'android'},
    {'device_model': 'Xiaomi Redmi Note 13', 'system_version': 'Android 13 (SDK 33)', 'app_version': 'BGram 11.9.0', 'lang_code': 'es', 'lang_pack': 'android'},
    {'device_model': 'Samsung Galaxy A32 5G', 'system_version': 'Android 13 (SDK 33)', 'app_version': 'Plus Messenger 11.12.0', 'lang_code': 'ar', 'lang_pack': 'android'},
    {'device_model': 'Motorola Edge 40 Ultra', 'system_version': 'Android 14 (SDK 34)', 'app_version': 'Plus Messenger 10.8.0', 'lang_code': 'ar', 'lang_pack': 'android'}
]

# === حالات المحادثة ===
(
    MAIN_MENU, ADD_ACCOUNT_CATEGORY, ADD_ACCOUNT_PHONE,
    ADD_ACCOUNT_PHONE_HANDLE_EXISTING, ADD_ACCOUNT_CODE,
    ADD_ACCOUNT_PASSWORD, DELETE_CATEGORY_SELECT,
    DELETE_ACCOUNT_SELECT, VIEW_CATEGORY_SELECT, VIEW_ACCOUNTS,
    CHECK_CATEGORY_SELECT, CHECK_ACCOUNT_SELECT, CHECK_ACCOUNT_DETAILS,
    CHECK_ACCOUNTS_IN_PROGRESS, STORAGE_CATEGORY_SELECT, STORAGE_ACCOUNT_SELECT
) = range(16)

# === إنشاء قاعدة البيانات ===
def init_db():
    cursor = db_conn.cursor()
    # جدول الفئات
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS categories (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    # جدول الحسابات
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS accounts (
            id TEXT PRIMARY KEY,
            category_id TEXT NOT NULL,
            username TEXT,
            session_str TEXT NOT NULL,
            phone TEXT NOT NULL,
            device_info TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_used TIMESTAMP,
            FOREIGN KEY (category_id) REFERENCES categories(id)
        )
    ''')
    # التأكد من وجود فئة "حسابات التخزين"
    cursor.execute(
        "INSERT OR IGNORE INTO categories (id, name) VALUES (?, ?)",
        (str(uuid.uuid4()), "حسابات التخزين")
    )
    db_conn.commit()

init_db()

# === دوال التشفير ===
def get_encryption_key():
    """إعادة استخدام مفتاح التشفير المحسوب مسبقاً"""
    global KEY
    # التحقق من وجود المفتاح وتوليده إذا لزم الأمر
    if KEY is None:
        KEY = PBKDF2(
            PASSPHRASE,
            SALT,
            dkLen=32,  # 256-bit key
            count=100000,
            prf=lambda p, s: hashlib.sha256(p + s).digest()
        )
    return KEY

def encrypt_session(session_bytes: bytes) -> str:
    """تشفير جلسة TDLib باستخدام AES-CBC"""
    try:
        key = get_encryption_key()
        cipher = AES.new(key, AES.MODE_CBC)
        ct_bytes = cipher.encrypt(pad(session_bytes, AES.block_size))
        encrypted = cipher.iv + ct_bytes  # IV + النص المشفر
        return base64.b64encode(encrypted).decode('utf-8')
    except Exception as e:
        logger.error(f"خطأ في تشفير الجلسة: {str(e)}")
        raise e

def decrypt_session(enc: str) -> bytes:
    """فك تشفير جلسة TDLib باستخدام AES-CBC"""
    try:
        key = get_encryption_key()
        encrypted = base64.b64decode(enc.encode('utf-8'))
        
        # التحقق من طول البيانات
        if len(encrypted) < 16:
            raise ValueError("البيانات المشفرة أقصر من الطول المتوقع")
            
        iv = encrypted[:16]  # أول 16 بايت هي IV
        ct = encrypted[16:]
        
        cipher = AES.new(key, AES.MODE_CBC, iv=iv)
        decrypted = unpad(cipher.decrypt(ct), AES.block_size)
        return decrypted
    except Exception as e:
        logger.error(f"خطأ في فك تشفير الجلسة: {str(e)}")
        raise e

def get_random_device():
    """اختيار جهاز عشوائي من القائمة مع تحديث الإصدارات"""
    device = random.choice(DEVICES)
    return {
        'device_model': device['device_model'],
        'system_version': device['system_version'],
        'app_version': device['app_version'],
        'lang_code': device.get('lang_code', 'en'),
        'lang_pack': device.get('lang_pack', 'android')
    }

def validate_phone(phone: str) -> bool:
    """التحقق من صحة رقم الهاتف بدقة أعلى"""
    # دعم الأرقام بدون رمز الدولي (تخمين الرمز)
    if phone.startswith('0'):
        phone = '+967' + phone[1:]  # مثال لتعديل الأرقام اليمنية
        
    pattern = r'^\+\d{7,15}$'
    return re.match(pattern, phone) is not None

def validate_code(code: str) -> bool:
    """التحقق من صحة رمز التحقق مع دعم رموز أطول"""
    code = code.replace(' ', '').replace('-', '').replace(',', '')
    # دعم رموز من 5 إلى 8 أرقام (بعض الأنظمة تستخدم رموز أطول)
    return re.match(r'^\d{5,8}$', code) is not None

def owner_only(func):
    async def wrapper(*args, **kwargs):
        update = None
        for arg in args:
            if isinstance(arg, Update):
                update = arg
                break
        if not update:
            for value in kwargs.values():
                if isinstance(value, Update):
                    update = value
                    break
        if update:
            if update.message:
                uid = update.message.from_user.id
            elif update.callback_query:
                uid = update.callback_query.from_user.id
            else:
                uid = None
        else:
            uid = None
        if uid not in ADMIN_IDS:
            if update and update.callback_query:
                await update.callback_query.answer("⛔ هذا البوت مخصص للمالك فقط.", show_alert=True)
            elif update and update.message:
                await update.message.reply_text("⛔ هذا البوت مخصص للمالك فقط.")
            return
        return await func(*args, **kwargs)
    return wrapper

# === دوال مساعدة TDLib ===
class TDLibClient:
    def __init__(self, api_id, api_hash, device_info, phone=None, db_directory=None):
        self.client = tdjson.td_json_client_create()
        self.api_id = api_id
        self.api_hash = api_hash
        self.device_info = device_info
        self.phone = phone
        self.db_directory = db_directory or tempfile.mkdtemp()
        
        self.auth_state = None
        self.auth_event = asyncio.Event()
        self.me = None
        self.loop_task = None

    def send(self, query):
        query_str = json.dumps(query).encode('utf-8')
        tdjson.td_json_client_send(self.client, query_str)

    def receive(self, timeout=10.0):
        result = tdjson.td_json_client_receive(self.client, ctypes.c_double(timeout))
        if result:
            return json.loads(result.decode('utf-8'))
        return None

    async def _event_loop(self):
        """حلقة مخصصة لمعالجة الأحداث بشكل مستمر."""
        logger.debug("Starting TDLib event loop.")
        while True:
            try:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event:
                    logger.debug(f"Event received: {event.get('@type')}")
                    if event.get('@type') == 'updateAuthorizationState':
                        self.auth_state = event['authorization_state']['@type']
                        logger.info(f"Authorization state updated: {self.auth_state}")
                        self.auth_event.set() # Signal that a new auth state is available
            except Exception as e:
                logger.error(f"Error in event loop: {e}")
                break
            await asyncio.sleep(0.01)

    async def _wait_for_state(self, expected_state, timeout=30.0):
        """الانتظار حتى يتم الوصول إلى حالة مصادقة معينة."""
        logger.info(f"Waiting for state: {expected_state}")
        try:
            async with asyncio.timeout(timeout):
                while self.auth_state != expected_state:
                    self.auth_event.clear()
                    await self.auth_event.wait()
            logger.info(f"Successfully reached state: {expected_state}")
            return True
        except asyncio.TimeoutError:
            logger.error(f"Timeout waiting for state {expected_state}. Current state: {self.auth_state}")
            return False

    async def start(self):
        """بدء العميل وحلقة الأحداث."""
        if not self.loop_task:
            self.loop_task = asyncio.create_task(self._event_loop())

        # إرسال معاملات TDLib
        params = {
            '@type': 'setTdlibParameters',
            'database_directory': self.db_directory,
            'use_message_database': True,
            'use_secret_chats': True,
            'api_id': self.api_id,
            'api_hash': self.api_hash,
            'system_language_code': 'en',
            'device_model': self.device_info['device_model'],
            'system_version': self.device_info['system_version'],
            'application_version': self.device_info['app_version'],
            'enable_storage_optimizer': True
        }
        self.send(params)
        
        # انتظار حالة طلب مفتاح التشفير
        if not await self._wait_for_state('authorizationStateWaitEncryptionKey'):
            raise Exception("Failed to get authorizationStateWaitEncryptionKey")
        
        # إرسال مفتاح التشفير (فارغ للجلسات الجديدة)
        self.send({'@type': 'checkDatabaseEncryptionKey', 'encryption_key': ''})

    async def login(self):
        """إدارة عملية تسجيل الدخول الكاملة."""
        await self.start()
        
        if self.auth_state == 'authorizationStateReady':
             logger.info("Client is already authorized.")
             await self.get_me()
             return

        if await self._wait_for_state('authorizationStateWaitPhoneNumber', timeout=15):
            self.send({
                '@type': 'setAuthenticationPhoneNumber',
                'phone_number': self.phone
            })

        if await self._wait_for_state('authorizationStateWaitCode', timeout=15):
            # The bot should now ask for the code
            return
        
        # Handle cases where it jumps to other states
        if self.auth_state == 'authorizationStateReady':
            await self.get_me()

    async def send_code(self, code):
        self.send({'@type': 'checkAuthenticationCode', 'code': str(code)})
        await self._wait_for_state('authorizationStateReady', timeout=20)
        if self.auth_state != 'authorizationStateReady':
             if self.auth_state != 'authorizationStateWaitPassword':
                raise Exception(f"Failed to login with code. Current state: {self.auth_state}")

    async def send_password(self, password):
        self.send({'@type': 'checkAuthenticationPassword', 'password': password})
        if not await self._wait_for_state('authorizationStateReady', timeout=20):
            raise Exception(f"Failed to login with password. Current state: {self.auth_state}")

    async def get_me(self):
        self.send({'@type': 'getMe'})
        async with asyncio.timeout(20):
            while not self.me:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'user':
                    self.me = event
                    logger.info(f"User info received: {self.me.get('first_name')}")
                    return self.me
                elif event and event.get('@type') == 'error':
                    raise Exception(f"TDLib error on getMe: {event.get('message')}")
        return self.me

    async def close(self):
        if self.loop_task:
            self.loop_task.cancel()
        try:
            self.send({'@type': 'close'})
            await asyncio.sleep(2)
        finally:
            tdjson.td_json_client_destroy(self.client)
            if self.db_directory and os.path.exists(self.db_directory):
                try:
                    await asyncio.to_thread(shutil.rmtree, self.db_directory)
                except Exception as e:
                    logger.error(f"Error removing temp directory: {e}")

    def save_session(self):
        if not self.db_directory:
            return None
        time.sleep(2)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for root, _, files in os.walk(self.db_directory):
                for file in files:
                    file_path = os.path.join(root, file)
                    arcname = os.path.relpath(file_path, self.db_directory)
                    zf.write(file_path, arcname)
        buffer.seek(0)
        return base64.b64encode(buffer.getvalue()).decode('utf-8')

    @staticmethod
    async def load_session(session_str, api_id, api_hash, device_info):
        session_bytes = base64.b64decode(session_str.encode('utf-8'))
        db_directory = tempfile.mkdtemp()
        
        buffer = io.BytesIO(session_bytes)
        with zipfile.ZipFile(buffer, 'r') as zf:
            zf.extractall(db_directory)
        
        if isinstance(device_info, str):
            device_info = json.loads(device_info)
            
        client = TDLibClient(api_id, api_hash, device_info, db_directory=db_directory)
        await client.start()
        
        if not await client._wait_for_state('authorizationStateReady', timeout=20):
             raise Exception("Session is invalid or expired.")
        
        await client.get_me()
        return client
        
    # ===== دوال مساعدة إضافية للتعامل مع المجموعات =====
    async def search_public_chat(self, username):
        self.send({'@type': 'searchPublicChat', 'username': username})
        async with asyncio.timeout(10):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'chat':
                    return event
                elif event and event.get('@type') == 'error':
                    return None
    
    async def get_chat(self, chat_id):
        self.send({'@type': 'getChat', 'chat_id': chat_id})
        async with asyncio.timeout(10):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'chat':
                    return event
                elif event and event.get('@type') == 'error':
                    return None
                    
    async def get_supergroup_full_info(self, supergroup_id):
        self.send({'@type': 'getSupergroupFullInfo', 'supergroup_id': supergroup_id})
        async with asyncio.timeout(10):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'supergroupFullInfo':
                    return event
                elif event and event.get('@type') == 'error':
                    return None

    async def get_supergroup_members(self, supergroup_id, offset=0, limit=200, filter={'@type': 'supergroupMembersFilterRecent'}):
        self.send({
            '@type': 'getSupergroupMembers',
            'supergroup_id': supergroup_id,
            'filter': filter,
            'offset': offset,
            'limit': limit
        })
        async with asyncio.timeout(20):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'chatMembers':
                    return event['members']
                elif event and event.get('@type') == 'error':
                    logger.error(f"Error getting members: {event['message']}")
                    return []
        
# ========== معالجات الأوامر الرئيسية ==========
def get_categories_keyboard(page=0, action="check"):
    cursor = db_conn.cursor()
    cursor.execute("""
        SELECT c.id, c.name, COUNT(a.id)
        FROM categories c
        LEFT JOIN accounts a ON c.id = a.category_id
        GROUP BY c.id
        ORDER BY c.created_at DESC
    """)
    categories = cursor.fetchall()
    if not categories:
        return None
    total_pages = (len(categories) + PAGE_SIZE - 1) // PAGE_SIZE
    start_idx = page * PAGE_SIZE
    end_idx = start_idx + PAGE_SIZE
    page_categories = categories[start_idx:end_idx]
    keyboard = []
    for category_id, category_name, account_count in page_categories:
        if action != "storage" or category_name != "حسابات التخزين":
            keyboard.append([InlineKeyboardButton(
                f"{category_name} ({account_count})",
                callback_data=f"{action}_category_{category_id}"
            )])
    navigation_buttons = []
    if page > 0:
        navigation_buttons.append(InlineKeyboardButton("◀️ السابق", callback_data=f"prev_{page}"))
    if end_idx < len(categories):
        navigation_buttons.append(InlineKeyboardButton("▶️ التالي", callback_data=f"next_{page}"))
    if navigation_buttons:
        keyboard.append(navigation_buttons)
    keyboard.append([InlineKeyboardButton("الغاء", callback_data="cancel")])
    return InlineKeyboardMarkup(keyboard)

def get_accounts_keyboard(category_id, page=0, action_prefix="account"):
    cursor = db_conn.cursor()
    cursor.execute("""
        SELECT id, phone
        FROM accounts
        WHERE category_id = ?
        ORDER BY created_at DESC
    """, (category_id,))
    accounts = cursor.fetchall()
    if not accounts:
        return None
    total_pages = (len(accounts) + PAGE_SIZE - 1) // PAGE_SIZE
    start_idx = page * PAGE_SIZE
    end_idx = start_idx + PAGE_SIZE
    page_accounts = accounts[start_idx:end_idx]
    keyboard = []
    for account_id, phone in page_accounts:
        keyboard.append([InlineKeyboardButton(phone, callback_data=f"{action_prefix}_{account_id}")])
    navigation_buttons = []
    if page > 0:
        navigation_buttons.append(InlineKeyboardButton("◀️ السابق", callback_data=f"prev_{page}"))
    if end_idx < len(accounts):
        navigation_buttons.append(InlineKeyboardButton("▶️ التالي", callback_data=f"next_{page}"))
    if navigation_buttons:
        keyboard.append(navigation_buttons)
    keyboard.append([InlineKeyboardButton("رجوع", callback_data="back_categories")])
    keyboard.append([InlineKeyboardButton("الغاء", callback_data="cancel")])
    return InlineKeyboardMarkup(keyboard)

@owner_only
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    keyboard = [
        ["➕ اضافه الحسابات"],
        ["👁️ عرض الحسابات"],
        ["🗑️ حذف حساب"],
        ["🔍 فحص الحسابات"],
        ["📦 حسابات التخزين"],
        ["🔄 تحديث جلسات التخزين"]
    ]
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text(
        "👋 مرحباً بك في نظام إدارة حسابات التليجرام!\n"
        "اختر أحد الخيارات من القائمة أدناه:",
        reply_markup=reply_markup
    )
    return MAIN_MENU

@owner_only
async def main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text
    if text == "➕ اضافه الحسابات":
        await update.message.reply_text(
            "📁 الرجاء إدخال اسم الفئة التي تريد تخزين الحساب فيها:",
            reply_markup=ReplyKeyboardRemove()
        )
        return ADD_ACCOUNT_CATEGORY
    elif text == "👁️ عرض الحسابات":
        keyboard = get_categories_keyboard(action="view")
        if not keyboard:
            await update.message.reply_text("❌ لا توجد فئات متاحة.")
            return MAIN_MENU
        await update.message.reply_text(
            "📁 اختر الفئة لعرض حساباتها:",
            reply_markup=keyboard
        )
        return VIEW_CATEGORY_SELECT
    elif text == "🗑️ حذف حساب":
        keyboard = get_categories_keyboard(action="delete")
        if not keyboard:
            await update.message.reply_text("❌ لا توجد فئات متاحة.")
            return MAIN_MENU
        await update.message.reply_text(
            "📁 اختر الفئة التي تحتوي على الحساب الذي تريد حذفه:",
            reply_markup=keyboard
        )
        return DELETE_CATEGORY_SELECT
    elif text == "🔍 فحص الحسابات":
        keyboard = get_categories_keyboard(action="check")
        if not keyboard:
            await update.message.reply_text("❌ لا توجد فئات متاحة.")
            return MAIN_MENU
        await update.message.reply_text(
            "📁 اختر الفئة لفحص حساباتها:",
            reply_markup=keyboard
        )
        return CHECK_CATEGORY_SELECT
    elif text == "📦 حسابات التخزين":
        keyboard = get_categories_keyboard(action="storage")
        if not keyboard:
            await update.message.reply_text("❌ لا توجد فئات متاحة.")
            return MAIN_MENU
        await update.message.reply_text(
            "📁 اختر الفئة التي تحتوي على الحساب المراد نقله للتخزين:",
            reply_markup=keyboard
        )
        return STORAGE_CATEGORY_SELECT
    elif text == "🔄 تحديث جلسات التخزين":
        await update.message.reply_text("جاري تحديث جلسات حسابات التخزين...")
        await refresh_storage_sessions(update, context)
        return MAIN_MENU
    await update.message.reply_text("❌ خيار غير صالح. الرجاء الاختيار من القائمة.")
    return MAIN_MENU

@owner_only
async def refresh_storage_sessions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تحديث جلسات حسابات التخزين مع معالجة حالات المصادقة المختلفة"""
    try:
        # الحصول على فئة التخزين
        cursor = db_conn.cursor()
        cursor.execute("SELECT id FROM categories WHERE name = ?", ("حسابات التخزين",))
        storage_category = cursor.fetchone()
        if not storage_category:
            await update.message.reply_text("❌ فئة التخزين غير موجودة.")
            return
        
        # جلب جميع حسابات التخزين
        cursor.execute("""
            SELECT id, phone, session_str, device_info 
            FROM accounts 
            WHERE category_id = ?
        """, (storage_category[0],))
        accounts = cursor.fetchall()
        
        if not accounts:
            await update.message.reply_text("❌ لا توجد حسابات في فئة التخزين.")
            return
        
        success_count = 0
        failed_count = 0
        need_verification = []
        
        for account in accounts:
            account_id, phone, session_str, device_info_str = account
            client = None
            try:
                # تحليل معلومات الجهاز
                device_info = json.loads(device_info_str) if device_info_str else get_random_device()
                
                # تحميل الجلسة
                client = TDLibClient.load_session(session_str, API_ID, API_HASH, device_info)
                
                # تهيئة العميل وانتظار الحالة الصالحة
                client.initialize()
                start_time = time.time()
                auth_state = None
                
                # انتظار تحديث حالة المصادقة
                while time.time() - start_time < 15:  # 15 ثانية كحد أقصى
                    auth_state = client.auth_state.get('@type') if client.auth_state else None
                    if auth_state in (
                        'authorizationStateReady',
                        'authorizationStateWaitPassword',
                        'authorizationStateWaitPhoneNumber',
                        'authorizationStateWaitCode'
                    ):
                        break
                    time.sleep(0.5)
                
                # معالجة الحالات المختلفة
                if auth_state == 'authorizationStateReady':
                    # الحالة المثالية - الحساب جاهز
                    me = client.get_me()
                    new_session = client.save_session()
                    cursor.execute(
                        "UPDATE accounts SET session_str = ? WHERE id = ?",
                        (new_session, account_id)
                    )
                    db_conn.commit()
                    success_count += 1
                    logger.info(f"✅ تم تحديث جلسة الحساب: {phone}")
                
                elif auth_state == 'authorizationStateWaitPassword':
                    # الحساب محمي بكلمة مرور
                    # يمكنك إضافة آلية معالجة كلمات المرور هنا إذا كانت متوفرة
                    logger.warning(f"⚠️ الحساب {phone} يحتاج إلى كلمة مرور")
                    failed_count += 1
                
                elif auth_state in ('authorizationStateWaitPhoneNumber', 'authorizationStateWaitCode'):
                    # الجلسة منتهية الصلاحية وتحتاج إلى إعادة تسجيل
                    need_verification.append(phone)
                    logger.warning(f"⚠️ الحساب {phone} يحتاج إلى إعادة تسجيل الدخول")
                
                else:
                    # حالة غير متوقعة
                    logger.error(f"❌ حالة غير متوقعة للحساب {phone}: {auth_state}")
                    failed_count += 1
            
            except Exception as e:
                logger.exception(f"❌ فشل تحديث جلسة الحساب {phone}: {str(e)}")
                failed_count += 1
            
            finally:
                if client:
                    try:
                        client.close()
                    except:
                        pass
        
        # إعداد رسالة النتيجة
        message = f"✅ تم تحديث {success_count} حساب بنجاح\n"
        message += f"❌ فشل تحديث {failed_count} حساب\n"
        
        if need_verification:
            message += "\n⚠️ الحسابات التالية تحتاج إلى إعادة تسجيل الدخول:\n"
            message += "\n".join([f"- {phone}" for phone in need_verification])
            message += "\n\nالرجاء استخدام أمر /add_account لإضافتها مرة أخرى"
        
        await update.message.reply_text(message)
    
    except Exception as e:
        logger.exception("خطأ في تحديث الجلسات")
        await update.message.reply_text(f"❌ حدث خطأ أثناء تحديث الجلسات: {e}")

@owner_only
async def add_account_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category_name = update.message.text.strip()
    context.user_data['category_name'] = category_name
    category_id = str(uuid.uuid4())
    cursor = db_conn.cursor()
    cursor.execute(
        "INSERT OR IGNORE INTO categories (id, name) VALUES (?, ?)",
        (category_id, category_name)
    )
    db_conn.commit()
    await update.message.reply_text(
        "📱 الرجاء إرسال رقم الهاتف بصيغة دولية (مثال: +967771234567)\n"
        "❌ للإلغاء: /cancel"
    )
    return ADD_ACCOUNT_PHONE

async def start_phone_verification(update, context):
    phone = context.user_data['phone']
    try:
        device = get_random_device()
        # نستخدم الكلاس الجديد
        client = TDLibClient(API_ID, API_HASH, device, phone=phone)
        context.user_data['td_client'] = client
        context.user_data['device_info'] = device
        
        await client.login() # الدالة الجديدة تدير العملية

        if client.auth_state == 'authorizationStateWaitCode':
            msg = (
                "✅ تم إرسال رمز التحقق إلى حسابك.\n"
                "🔢 أرسل الرمز الآن:\n"
                "❌ للإلغاء: /cancel"
            )
            if isinstance(update, Update):
                await update.message.reply_text(msg)
            else: # From callback query
                await update.edit_message_text(msg)
            return ADD_ACCOUNT_CODE
        elif client.auth_state == 'authorizationStateReady':
             # Already logged in, maybe a previous session existed
            return await finalize_account_registration(update, context, client)
        else:
            raise Exception(f"Unexpected auth state after login attempt: {client.auth_state}")

    except Exception as e:
        logger.exception("Verification error")
        error_msg = f"❌ حدث خطأ: {e}"
        if isinstance(update, Update):
            await update.message.reply_text(error_msg)
        else:
            await update.edit_message_text(error_msg)
        return ConversationHandler.END

@owner_only
async def add_account_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    phone = update.message.text.strip()
    if not validate_phone(phone):
        await update.message.reply_text("❌ رقم الهاتف غير صالح. الرجاء إرسال رقم بصيغة دولية صحيحة.")
        return ADD_ACCOUNT_PHONE
    cursor = db_conn.cursor()
    cursor.execute("SELECT id FROM accounts WHERE phone = ?", (phone,))
    existing_account = cursor.fetchone()
    if existing_account:
        keyboard = [
            [InlineKeyboardButton("حذف الحساب القديم وإضافة جديد", callback_data="replace_account")],
            [InlineKeyboardButton("استخدام رقم آخر", callback_data="use_another")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text(
            "⚠️ هذا الرقم مسجل مسبقاً في النظام.\n"
            "اختر أحد الخيارات:",
            reply_markup=reply_markup
        )
        context.user_data['phone'] = phone
        return ADD_ACCOUNT_PHONE_HANDLE_EXISTING
    context.user_data['phone'] = phone
    return await start_phone_verification(update, context)

@owner_only
async def handle_existing_account(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    choice = query.data
    phone = context.user_data.get('phone')
    cursor = db_conn.cursor()
    if choice == "replace_account":
        cursor.execute("DELETE FROM accounts WHERE phone = ?", (phone,))
        db_conn.commit()
        await query.edit_message_text("✅ تم حذف الحساب القديم. الرجاء المتابعة لإضافة الحساب الجديد.")
        return await start_phone_verification(query, context)
    elif choice == "use_another":
        await query.edit_message_text("📱 الرجاء إرسال رقم هاتف جديد:")
        return ADD_ACCOUNT_PHONE

@owner_only
async def add_account_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    code = re.sub(r'\D', '', update.message.text.strip())
    if not code.isdigit() or len(code) < 5:
        await update.message.reply_text("❌ رمز التحقق غير صالح. الرجاء إرسال رمز مكون من 5-6 أرقام.")
        return ADD_ACCOUNT_CODE
        
    client: TDLibClient = context.user_data.get('td_client')
    if not client:
        await update.message.reply_text("❌ انتهت جلسة التسجيل. الرجاء البدء من جديد.")
        return ConversationHandler.END
        
    try:
        await client.send_code(code)
        
        if client.auth_state == 'authorizationStateReady':
            return await finalize_account_registration(update, context, client)
        elif client.auth_state == 'authorizationStateWaitPassword':
            await update.message.reply_text(
                "🔒 هذا الحساب محمي بكلمة مرور.\n"
                "🔑 أرسل كلمة المرور الآن:"
            )
            return ADD_ACCOUNT_PASSWORD
        else:
             raise Exception(f"Unexpected state after sending code: {client.auth_state}")

    except Exception as e:
        logger.exception(f"فشل تسجيل الدخول بالكود")
        error_msg = f"❌ فشل تسجيل الدخول: {e}"
        if "PHONE_CODE_INVALID" in str(e):
            error_msg = "❌ رمز التحقق غير صحيح."
        await update.message.reply_text(error_msg)
        return ADD_ACCOUNT_CODE


@owner_only
async def add_account_password(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    password = update.message.text.strip()
    client: TDLibClient = context.user_data.get('td_client')
    if not client:
        await update.message.reply_text("❌ انتهت جلسة التسجيل. الرجاء البدء من جديد.")
        return ConversationHandler.END
        
    try:
        await client.send_password(password)
        if client.auth_state == 'authorizationStateReady':
            return await finalize_account_registration(update, context, client)
        else:
            raise Exception("Password was incorrect or another error occurred.")
            
    except Exception as e:
        logger.exception("فشل تسجيل الدخول بكلمة المرور")
        await update.message.reply_text(f"❌ فشل تسجيل الدخول: {e}")
        return ADD_ACCOUNT_PASSWORD

async def finalize_account_registration(update: Update, context: ContextTypes.DEFAULT_TYPE, client: TDLibClient) -> int:
    try:
        # get_me should already be called if login was successful
        me = client.me or await client.get_me()
        if not me:
            raise Exception("Could not retrieve user info after login.")

        phone = context.user_data['phone']
        category_name = context.user_data['category_name']
        device_info = context.user_data['device_info']
        
        session_base64 = client.save_session()
        if not session_base64:
            raise Exception("فشل في حفظ الجلسة")
            
        # The new load_session is robust, so we can trust it for testing
        test_client = None
        try:
            logger.info("Testing saved session...")
            test_client = await TDLibClient.load_session(session_base64, API_ID, API_HASH, device_info)
            if not test_client.me or test_client.me['id'] != me['id']:
                 raise Exception("Session test failed: user mismatch.")
            logger.info("Session test successful.")
        finally:
            if test_client:
                await test_client.close()
        
        # حفظ في قاعدة البيانات
        cursor = db_conn.cursor()
        cursor.execute("SELECT id FROM categories WHERE name = ?", (category_name,))
        row = cursor.fetchone()
        if not row:
            # Create category if it doesn't exist from the name
            category_id = str(uuid.uuid4())
            cursor.execute("INSERT INTO categories (id, name) VALUES (?, ?)", (category_id, category_name))
        else:
            category_id = row['id']

        account_id = str(uuid.uuid4())
        
        cursor.execute(
            "INSERT INTO accounts (id, category_id, username, session_str, phone, device_info) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                account_id,
                category_id,
                me.get('username', ''),
                session_base64,
                phone,
                json.dumps(device_info)
            )
        )
        db_conn.commit()
        username = me.get('username', 'غير معروف')
        await update.message.reply_text(
            f"✅ تم تسجيل الحساب بنجاح في فئة '{category_name}'!\n\n"
            f"📱 الهاتف: {phone}\n"
            f"👤 المستخدم: @{username}"
        )
        
    except Exception as e:
        logger.exception("Finalization error")
        await update.message.reply_text(f"❌ حدث خطأ أثناء حفظ الحساب: {e}")
    finally:
        if client:
            await client.close()
        context.user_data.clear()
        
    # Go back to the main menu
    keyboard = [
        ["➕ اضافه الحسابات"], ["👁️ عرض الحسابات"],
        ["🗑️ حذف حساب"], ["🔍 فحص الحسابات"],
        ["📦 حسابات التخزين"], ["🔄 تحديث جلسات التخزين"]
    ]
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text("اختر خيارًا:", reply_markup=reply_markup)
    return MAIN_MENU

async def session_monitor(context: ContextTypes.DEFAULT_TYPE):
    """مراقبة جودة الجلسات المحفوظة"""
    cursor = db_conn.cursor()
    cursor.execute("SELECT id, session_str, device_info FROM accounts")
    accounts = cursor.fetchall()
    
    for account in accounts:
        account_id, session_str, device_info_str = account
        device_info = json.loads(device_info_str) if device_info_str else {}
        
        try:
            # محاولة تحميل الجلسة
            client = TDLibClient.load_session(
                session_str,
                API_ID,
                API_HASH,
                device_info
            )
            
            # اختبار الجلسة
            me = client.get_me()
            if not me:
                logger.warning(f"جلسة غير صالحة للحساب: {account_id}")
                
                # إعادة تسجيل الحساب
                await refresh_account_session(account_id)
                
        except Exception as e:
            logger.error(f"خطأ في مراقبة الجلسة {account_id}: {str(e)}")
            
        finally:
            try:
                client.close()
            except:
                pass

@owner_only
async def view_category_select(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    if query.data.startswith("view_category_"):
        category_id = query.data.split("_")[2]
        context.user_data['view_category_id'] = category_id
        context.user_data['view_page'] = 0
        cursor = db_conn.cursor()
        cursor.execute("SELECT name FROM categories WHERE id = ?", (category_id,))
        category_name = cursor.fetchone()['name']
        keyboard = get_accounts_keyboard(category_id, 0, "view_account")
        if not keyboard:
            await query.edit_message_text(f"❌ لا توجد حسابات في فئة '{category_name}'.")
            return await start_from_query(query, context)
        await query.edit_message_text(
            f"📋 حسابات فئة '{category_name}':",
            reply_markup=keyboard
        )
        return VIEW_ACCOUNTS
    if query.data.startswith("prev_") or query.data.startswith("next_"):
        page = int(query.data.split("_")[1])
        context.user_data['view_page'] = page
        keyboard = get_categories_keyboard(page, action="view")
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return VIEW_CATEGORY_SELECT
    return VIEW_CATEGORY_SELECT

@owner_only
async def view_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    category_id = context.user_data['view_category_id']
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    if query.data == "back_categories":
        keyboard = get_categories_keyboard(action="view")
        await query.edit_message_text(
            "📁 اختر الفئة لعرض حساباتها:",
            reply_markup=keyboard
        )
        return VIEW_CATEGORY_SELECT
    if query.data.startswith("view_account_"):
        account_id = query.data.split("_")[2]
        cursor = db_conn.cursor()
        cursor.execute("""
            SELECT a.phone, c.name
            FROM accounts a
            JOIN categories c ON a.category_id = c.id
            WHERE a.id = ?
        """, (account_id,))
        row = cursor.fetchone()
        phone = row['phone'] if row else "غير معروف"
        category_name = row['name'] if row else "غير معروف"
        await query.edit_message_text(
            f"📋 تفاصيل الحساب:\n\n"
            f"📱 الهاتف: {phone}\n"
            f"📁 الفئة: {category_name}"
        )
        return VIEW_ACCOUNTS
    if query.data.startswith("prev_") or query.data.startswith("next_"):
        page = int(query.data.split("_")[1])
        context.user_data['view_page'] = page
        keyboard = get_accounts_keyboard(category_id, page, "view_account")
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return VIEW_ACCOUNTS
    return VIEW_ACCOUNTS

@owner_only
async def delete_category_select(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    if query.data.startswith("delete_category_"):
        category_id = query.data.split("_")[2]
        context.user_data['delete_category_id'] = category_id
        context.user_data['delete_page'] = 0
        cursor = db_conn.cursor()
        cursor.execute("SELECT name FROM categories WHERE id = ?", (category_id,))
        category_name = cursor.fetchone()['name']
        keyboard = get_accounts_keyboard(category_id, 0, "delete_account")
        if not keyboard:
            await query.edit_message_text(f"❌ لا توجد حسابات في فئة '{category_name}'.")
            return await start_from_query(query, context)
        await query.edit_message_text(
            f"📋 اختر الحساب لحذفه من فئة '{category_name}':",
            reply_markup=keyboard
        )
        return DELETE_ACCOUNT_SELECT
    if query.data.startswith("prev_") or query.data.startswith("next_"):
        page = int(query.data.split("_")[1])
        context.user_data['delete_page'] = page
        keyboard = get_categories_keyboard(page, action="delete")
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return DELETE_CATEGORY_SELECT
    return DELETE_CATEGORY_SELECT

@owner_only
async def delete_account_select(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    category_id = context.user_data['delete_category_id']
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    if query.data == "back_categories":
        keyboard = get_categories_keyboard(action="delete")
        await query.edit_message_text(
            "📁 اختر الفئة التي تحتوي على الحساب الذي تريد حذفه:",
            reply_markup=keyboard
        )
        return DELETE_CATEGORY_SELECT
    if query.data.startswith("delete_account_"):
        account_id = query.data.split("_")[2]
        cursor = db_conn.cursor()
        cursor.execute("SELECT phone FROM accounts WHERE id = ?", (account_id,))
        row = cursor.fetchone()
        phone = row['phone'] if row else "غير معروف"
        cursor.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        db_conn.commit()
        await query.edit_message_text(f"✅ تم حذف الحساب ({phone}) بنجاح.")
        return await start_from_query(query, context)
    if query.data.startswith("prev_") or query.data.startswith("next_"):
        page = int(query.data.split("_")[1])
        context.user_data['delete_page'] = page
        keyboard = get_accounts_keyboard(category_id, page, "delete_account")
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return DELETE_ACCOUNT_SELECT
    return DELETE_ACCOUNT_SELECT

async def check_category_select(client):
    try:
        client.send({
            '@type': 'sendMessage',
            'chat_id': 178220800,
            'input_message_content': {
                '@type': 'inputMessageText',
                'text': {'@type': 'formattedText', 'text': '/start', 'entities': []}
            }
        })
        await asyncio.sleep(3)
        client.send({
            '@type': 'getChatHistory',
            'chat_id': 178220800,
            'from_message_id': 0,
            'offset': 0,
            'limit': 1,
            'only_local': False
        })
        start_time = datetime.now()
        while (datetime.now() - start_time).seconds < 5:
            event = client.receive(timeout=1)
            if event:
                if event.get('@type') == 'messages':
                    messages = event.get('messages', [])
                    if messages:
                        message = messages[0]
                        if 'content' in message and 'text' in message['content']:
                            return message['content']['text']['text']
                elif event.get('@type') == 'error':
                    return f"❌ خطأ: {event['message']}"
        return "❌ لم يتم الحصول على معلومات القيود"
    except Exception as e:
        logger.exception("SpamBot error")
        return f"❌ فشل فحص القيود: {e}"

@owner_only
async def start_accounts_check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    category_id = context.user_data['check_category_id']
    cursor = db_conn.cursor()
    cursor.execute("""
        SELECT id, phone, session_str, device_info
        FROM accounts
        WHERE category_id = ?
        ORDER BY created_at DESC
    """, (category_id,))
    accounts = cursor.fetchall()
    if not accounts:
        await query.edit_message_text("❌ لا توجد حسابات في هذه الفئة.")
        return await start_from_query(query, context)
    context.user_data['check_accounts'] = accounts
    context.user_data['current_check_index'] = 0
    context.user_data['check_results'] = []
    context.user_data['status_message'] = None
    await query.edit_message_text("⏳ جار بدء عملية الفحص...")
    return await check_next_account(update, context)

@owner_only
async def check_next_account(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    accounts = context.user_data['check_accounts']
    index = context.user_data['current_check_index']
    if index >= len(accounts):
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="✅ تم الانتهاء من فحص جميع الحسابات بنجاح!"
        )
        return CHECK_ACCOUNT_SELECT
    account = accounts[index]
    account_id, phone, session_str, device_info_str = account
    device_info = json.loads(device_info_str) if account['device_info'] else {}
    try:
        client = TDLibClient.load_session(
            session_str,
            API_ID,
            API_HASH,
            device_info
        )
        me = client.get_me()
        restrictions = await check_category_select(client)
        cursor = db_conn.cursor()
        cursor.execute("UPDATE accounts SET last_used = ? WHERE id = ?", (datetime.now(), account_id))
        db_conn.commit()
        status = "✅" if me else "❌"
        is_restricted = "لا يمكنك إرسال الرسائل" in restrictions
        status_text = f"{status} {'مقيد' if is_restricted else 'غير مقيد'}"
        context.user_data['check_results'].append({
            'account_id': account_id,
            'phone': phone,
            'status': status,
            'status_text': status_text,
            'restrictions': restrictions,
            'username': me.get('usernames', {}).get('editable_username', '') if me else None,
            'user_id': me.get('id', '') if me else None,
            'error': None
        })
    except Exception as e:
        context.user_data['check_results'].append({
            'account_id': account_id,
            'phone': phone,
            'status': "❌",
            'status_text': f"❌ خطأ: {str(e)[:30]}",
            'restrictions': None,
            'username': None,
            'user_id': None,
            'error': str(e)
        })
        logger.exception("Error checking account")
    finally:
        try:
            client.close()
        except:
            pass
    await update_check_status_message(update, context)
    context.user_data['current_check_index'] += 1
    return await check_next_account(update, context)

@owner_only
async def update_check_status_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    results = context.user_data['check_results']
    keyboard = []
    for result in results:
        keyboard.append([InlineKeyboardButton(
            f"{result['phone']}: {result['status_text']}",
            callback_data=f"account_detail_{result['account_id']}"
        )])
    keyboard.append([InlineKeyboardButton("رجوع", callback_data="back_to_check_start")])
    message_text = "🔍 نتائج فحص الحسابات:\n"
    if context.user_data.get('status_message'):
        try:
            await context.bot.edit_message_text(
                chat_id=update.effective_chat.id,
                message_id=context.user_data['status_message'].message_id,
                text=message_text,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except:
            new_message = await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text=message_text,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            context.user_data['status_message'] = new_message
    else:
        new_message = await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=message_text,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        context.user_data['status_message'] = new_message

@owner_only
async def show_account_details(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    account_id = query.data.split("_")[2]
    account_result = None
    for result in context.user_data['check_results']:
        if result['account_id'] == account_id:
            account_result = result
            break
    if not account_result:
        await query.answer("❌ لم يتم العثور على تفاصيل هذا الحساب", show_alert=True)
        return CHECK_ACCOUNTS_IN_PROGRESS
    if account_result['error']:
        message_text = (
            f"📱 الهاتف: {account_result['phone']}\n"
            f"❌ حالة الحساب: غير نشط\n"
            f"⚠️ الخطأ: {account_result['error']}\n\n"
            "هذا الحساب غير قابل للاستخدام بسبب الخطأ أعلاه."
        )
    else:
        is_restricted = "لا يمكنك إرسال الرسائل" in account_result['restrictions']
        username = account_result['username'] or 'غير معروف'
        user_id = account_result['user_id'] or 'غير معروف'
        message_text = (
            f"📱 الهاتف: {account_result['phone']}\n"
            f"👤 المستخدم: @{username}\n"
            f"🆔 ID: {user_id}\n"
            f"🔒 حالة القيود: {'مقيد' if is_restricted else 'غير مقيد'}\n\n"
            f"📝 تفاصيل القيود:\n{account_result['restrictions']}"
        )
    keyboard = [
        [
            InlineKeyboardButton("🗑️ حذف الحساب", callback_data=f"delete_{account_id}"),
            InlineKeyboardButton("🔄 إعادة فحص", callback_data=f"recheck_{account_id}")
        ],
        [InlineKeyboardButton("🔙 رجوع إلى نتائج الفحص", callback_data="back_to_check_results")]
    ]
    await query.edit_message_text(
        message_text,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return CHECK_ACCOUNT_DETAILS

@owner_only
async def recheck_account(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    account_id = query.data.split("_")[1]
    cursor = db_conn.cursor()
    cursor.execute("SELECT phone, session_str, device_info FROM accounts WHERE id = ?", (account_id,))
    account = cursor.fetchone()
    if not account:
        await query.answer("❌ لم يتم العثور على الحساب", show_alert=True)
        return CHECK_ACCOUNT_DETAILS
    phone = account['phone']
    session_str = account['session_str']
    device_info = json.loads(account['device_info']) if account['device_info'] else {}
    try:
        client = TDLibClient.load_session(
            session_str,
            API_ID,
            API_HASH,
            device_info
        )
        me = client.get_me()
        restrictions = await check_category_select(client)
        cursor.execute("UPDATE accounts SET last_used = ? WHERE id = ?", (datetime.now(), account_id))
        db_conn.commit()
        status = "✅" if me else "❌"
        is_restricted = "لا يمكنك إرسال الرسائل" in restrictions
        status_text = f"{status} {'مقيد' if is_restricted else 'غير مقيد'}"
        username = me.get('usernames', {}).get('editable_username', '') if me else None
        user_id = me.get('id', '') if me else None
        for result in context.user_data['check_results']:
            if result['account_id'] == account_id:
                result.update({
                    'status': status,
                    'status_text': status_text,
                    'restrictions': restrictions,
                    'username': username,
                    'user_id': user_id,
                    'error': None
                })
                break
        client.close()
    except Exception as e:
        for result in context.user_data['check_results']:
            if result['account_id'] == account_id:
                result.update({
                    'status': "❌",
                    'status_text': f"❌ خطأ: {str(e)[:30]}",
                    'restrictions': None,
                    'username': None,
                    'user_id': None,
                    'error': str(e)
                })
                break
        logger.exception("Error rechecking account")
    await update_check_status_message(update, context)
    return await show_account_details(update, context)

@owner_only
async def delete_account_after_check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    account_id = query.data.split("_")[1]
    cursor = db_conn.cursor()
    cursor.execute("SELECT phone FROM accounts WHERE id = ?", (account_id,))
    row = cursor.fetchone()
    phone = row['phone'] if row else ""
    cursor.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    db_conn.commit()
    context.user_data['check_results'] = [r for r in context.user_data['check_results'] if r['account_id'] != account_id]
    await update_check_status_message(update, context)
    await query.answer(f"✅ تم حذف الحساب {phone}", show_alert=True)
    return await show_account_details(update, context)

@owner_only
async def start_from_query(query, context):
    await query.edit_message_text("العودة للقائمة الرئيسية...")
    await context.bot.send_message(
        chat_id=query.message.chat_id,
        text="اختر أحد الخيارات:",
        reply_markup=ReplyKeyboardMarkup([
            ["➕ اضافه الحسابات"],
            ["👁️ عرض الحسابات"],
            ["🗑️ حذف حساب"],
            ["🔍 فحص الحسابات"],
            ["📦 حسابات التخزين"]
        ], resize_keyboard=True)
    )
    return MAIN_MENU

@owner_only
async def back_to_check_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    category_id = context.user_data['check_category_id']
    cursor = db_conn.cursor()
    cursor.execute("SELECT name FROM categories WHERE id = ?", (category_id,))
    category_name = cursor.fetchone()['name']
    keyboard = [
        [InlineKeyboardButton("بدء فحص الحسابات", callback_data="start_accounts_check")],
        [InlineKeyboardButton("رجوع إلى قائمة الفئات", callback_data="back_to_check_categories")]
    ]
    await query.edit_message_text(
        f"🔍 اخترت فئة: {category_name}\n"
        "اضغط على 'بدء فحص الحسابات' لبدء عملية الفحص التلقائي",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return CHECK_ACCOUNT_SELECT

@owner_only
async def back_to_check_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data.pop('check_results', None)
    context.user_data.pop('check_accounts', None)
    keyboard = get_categories_keyboard(action="check")
    await query.edit_message_text(
        "📁 اختر الفئة لفحص حساباتها:",
        reply_markup=keyboard
    )
    return CHECK_CATEGORY_SELECT

@owner_only
async def back_to_check_results(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    await update_check_status_message(update, context)
    return CHECK_ACCOUNTS_IN_PROGRESS

@owner_only
async def cancel_operation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "تم إلغاء العملية.",
        reply_markup=ReplyKeyboardRemove()
    )
    return await start(update, context)

@owner_only
async def storage_category_select(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    if query.data.startswith("storage_category_"):
        category_id = query.data.split("_")[2]
        context.user_data['storage_category_id'] = category_id
        context.user_data['storage_page'] = 0
        cursor = db_conn.cursor()
        cursor.execute("SELECT name FROM categories WHERE id = ?", (category_id,))
        category_name = cursor.fetchone()['name']
        keyboard = get_accounts_keyboard(category_id, 0, "storage_account")
        if not keyboard:
            await query.edit_message_text(f"❌ لا توجد حسابات في فئة '{category_name}'.")
            return await start_from_query(query, context)
        await query.edit_message_text(
            f"📋 اختر الحساب لنقله إلى فئة التخزين من فئة '{category_name}':",
            reply_markup=keyboard
        )
        return STORAGE_ACCOUNT_SELECT
    if query.data.startswith("prev_") or query.data.startswith("next_"):
        page = int(query.data.split("_")[1])
        context.user_data['storage_page'] = page
        keyboard = get_categories_keyboard(page, action="storage")
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return STORAGE_CATEGORY_SELECT
    return STORAGE_CATEGORY_SELECT

@owner_only
async def storage_account_select(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    if query.data == "back_categories":
        keyboard = get_categories_keyboard(action="storage")
        await query.edit_message_text(
            "📁 اختر الفئة التي تحتوي على الحساب المراد نقله للتخزين:",
            reply_markup=keyboard
        )
        return STORAGE_CATEGORY_SELECT
    if query.data.startswith("storage_account_"):
        account_id = query.data.split("_")[2]
        cursor = db_conn.cursor()
        cursor.execute("SELECT id FROM categories WHERE name = ?", ("حسابات التخزين",))
        storage_category = cursor.fetchone()
        if not storage_category:
            storage_id = str(uuid.uuid4())
            cursor.execute(
                "INSERT INTO categories (id, name) VALUES (?, ?)",
                (storage_id, "حسابات التخزين")
            )
            storage_category_id = storage_id
        else:
            storage_category_id = storage_category['id']
        cursor.execute(
            "UPDATE accounts SET category_id = ? WHERE id = ?",
            (storage_category_id, account_id)
        )
        db_conn.commit()
        cursor.execute("SELECT phone FROM accounts WHERE id = ?", (account_id,))
        phone = cursor.fetchone()['phone']
        await query.edit_message_text(
            f"✅ تم نقل الحساب ({phone}) إلى فئة 'حسابات التخزين' بنجاح."
        )
        return await start_from_query(query, context)
    if query.data.startswith("prev_") or query.data.startswith("next_"):
        page = int(query.data.split("_")[1])
        category_id = context.user_data['storage_category_id']
        keyboard = get_accounts_keyboard(category_id, page, "storage_account")
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return STORAGE_ACCOUNT_SELECT
    return STORAGE_ACCOUNT_SELECT

def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start)],
        states={
            MAIN_MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND, main_menu)],
            ADD_ACCOUNT_CATEGORY: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_account_category),
                CommandHandler('cancel', cancel_operation)
            ],
            ADD_ACCOUNT_PHONE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_account_phone),
                CommandHandler('cancel', cancel_operation)
            ],
            ADD_ACCOUNT_PHONE_HANDLE_EXISTING: [
                CallbackQueryHandler(handle_existing_account)
            ],
            ADD_ACCOUNT_CODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_account_code),
                CommandHandler('cancel', cancel_operation)
            ],
            ADD_ACCOUNT_PASSWORD: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_account_password),
                CommandHandler('cancel', cancel_operation)
            ],
            VIEW_CATEGORY_SELECT: [CallbackQueryHandler(view_category_select)],
            VIEW_ACCOUNTS: [CallbackQueryHandler(view_accounts)],
            DELETE_CATEGORY_SELECT: [CallbackQueryHandler(delete_category_select)],
            DELETE_ACCOUNT_SELECT: [CallbackQueryHandler(delete_account_select)],
            CHECK_CATEGORY_SELECT: [CallbackQueryHandler(check_category_select)],
            CHECK_ACCOUNT_SELECT: [
                CallbackQueryHandler(start_accounts_check),
                CallbackQueryHandler(back_to_check_categories, pattern="back_to_check_categories")
            ],
            CHECK_ACCOUNTS_IN_PROGRESS: [
                CallbackQueryHandler(show_account_details, pattern="account_detail_"),
                CallbackQueryHandler(back_to_check_start, pattern="back_to_check_start")
            ],
            CHECK_ACCOUNT_DETAILS: [
                CallbackQueryHandler(delete_account_after_check, pattern="delete_"),
                CallbackQueryHandler(recheck_account, pattern="recheck_"),
                CallbackQueryHandler(back_to_check_results, pattern="back_to_check_results")
            ],
            STORAGE_CATEGORY_SELECT: [CallbackQueryHandler(storage_category_select)],
            STORAGE_ACCOUNT_SELECT: [CallbackQueryHandler(storage_account_select)]
        },
        fallbacks=[CommandHandler('cancel', cancel_operation)]
    )
    app.add_handler(conv_handler)
    logger.info("Starting bot...")
    app.run_polling()

if __name__ == '__main__':
    main()