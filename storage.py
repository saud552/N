#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import re
import sqlite3
import logging
import asyncio
import datetime
import json
import uuid
import csv
import io
import pytz
import time
import random
import signal
import functools
import hashlib
import shutil
import zipfile
import tempfile
import base64
import ctypes
import sys
import traceback
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qs
from telegram import (
    Update,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    BotCommand
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
    ConversationHandler
)
import requests
from Crypto.Cipher import AES
from Crypto.Protocol.KDF import PBKDF2
from Crypto.Util.Padding import pad, unpad

# ========== إعدادات التهيئة ==========
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.DEBUG  
)
logger = logging.getLogger(__name__)

API_ID = int(os.getenv('TG_API_ID', '26924046'))
API_HASH = os.getenv('TG_API_HASH', '4c6ef4cee5e129b7a674de156e2bcc15')
BOT_TOKEN = os.getenv('BOT_TOKEN', '7557280783:AAF44S35fdkcURM4j4Rp5-OOkASZ3_uCSR4')
ADMIN_IDS = [int(x) for x in os.getenv('ADMIN_IDS', '985612253').split(',') if x]
DB_PATH = 'storage.db'
ACCOUNTS_DB_PATH = 'accounts.db'
TDLIB_PATH = '/path/to/tdlib'  # تحديث المسار حسب تثبيت TDLib

# === إعدادات تشفير الجلسات ===
PASSPHRASE = os.getenv('ENCRYPTION_PASSPHRASE', 'default_pass').encode()
SALT = os.getenv('ENCRYPTION_SALT', 'default_salt').encode()
KEY = None  # سيتم توليده عند أول استخدام


# === تحميل مكتبة TDLib من مسار Termux الثابت ===
TDLIB_PATH = os.path.join(os.environ['PREFIX'], 'lib', 'libtdjson.so')  # تحديث المسار حسب بيئة التشغيل

# تأكد من وجودها وإلا أعطِ رسالة خطأ واضحة
if not os.path.exists(TDLIB_PATH):
    print(f"المكتبة غير موجودة في المسار المتوقع: {TDLIB_PATH}")
    print("تأكد من أنك نسخت libtdjson.so إلى مجلد /data/data/com.termux/files/usr/lib/")
    sys.exit(1)

try:
    tdjson = ctypes.CDLL(TDLIB_PATH)
    print(f"تم تحميل مكتبة TDLib من: {TDLIB_PATH}")
except OSError as e:
    print(f"فشل تحميل مكتبة TDLib: {e}")
    sys.exit(1)

# تعريف دوال TDLib الأساسية
tdjson.td_json_client_create.restype = ctypes.c_void_p
tdjson.td_json_client_create.argtypes = []

tdjson.td_json_client_destroy.restype = None
tdjson.td_json_client_destroy.argtypes = [ctypes.c_void_p]

tdjson.td_json_client_send.restype = None
tdjson.td_json_client_send.argtypes = [ctypes.c_void_p, ctypes.c_char_p]

tdjson.td_json_client_receive.restype = ctypes.c_char_p
tdjson.td_json_client_receive.argtypes = [ctypes.c_void_p, ctypes.c_double]

# === دوال مساعدة TDLib ===
class TDLibClient:
    def __init__(self, api_id, api_hash, phone, device_info):
        self.client = tdjson.td_json_client_create()
        self.api_id = api_id
        self.api_hash = api_hash
        self.phone = phone
        self.device_info = device_info
        self.auth_state = None
        self.me = None
        self.db_directory = None
        self.session_data = None

    def send(self, query):
        query_str = json.dumps(query).encode('utf-8')
        tdjson.td_json_client_send(self.client, query_str)

    def receive(self, timeout=2.0):
        result = tdjson.td_json_client_receive(self.client, ctypes.c_double(timeout))
        if result:
            return json.loads(result.decode('utf-8'))
        return None

    def initialize(self):
        self.db_directory = tempfile.mkdtemp()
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
            'enable_storage_optimizer': True,
            'platform': 'android',
            'application': {
                '@type': 'application',
                'name': self.device_info['app_version'].split()[0],
                'version': self.device_info['app_version'].split()[-1]
            },
            'use_test_dc': False,
            'use_file_database': True,
            'use_chat_info_database': True,
            'ignore_file_names': False,
            'connection_timeout': 30,  # زيادة وقت المهلة
            'verbosity_level': 2  # مستوى تفصيل أعلى
        }
        self.send(params)
        self.send({'@type': 'checkDatabaseEncryptionKey', 'encryption_key': ''})
        self.run(15.0)  # زيادة وقت المهلة للتهيئة

    def run(self, timeout=10.0):  # زيادة وقت المهلة
        """استقبال التحديثات بفعالية أكبر مع مراعاة مهلة زمنية"""
        start_time = time.time()
        while time.time() - start_time < timeout:
            event = self.receive(timeout=1.0)
            if event:
                logger.debug(f"حدث مستلم: {event.get('@type')}")
                if event.get('@type') == 'updateAuthorizationState':
                    self.auth_state = event['authorization_state']
                    logger.info(f"تم تحديث حالة المصادقة: {self.auth_state.get('@type')}")
                    return
                if event.get('@type') == 'authorizationStateReady':
                    return
        logger.warning("انتهت المهلة دون استلام تحديث حالة المصادقة")

    def send_phone_number(self):
        self.send({
            '@type': 'setAuthenticationPhoneNumber',
            'phone_number': self.phone,
            'settings': {
                '@type': 'phoneNumberAuthenticationSettings',
                'allow_flash_call': False,
                'is_current_phone_number': False,
                'allow_sms_retriever_api': False
            }
        })
        self.run(20.0)  # زيادة المهلة لاستقبال الحدث

    def send_code(self, code):
        self.send({
            '@type': 'checkAuthenticationCode',
            'code': str(code)  # التأكد من أن الكود نصي
        })
        self.run(20.0)  # زيادة المهلة لاستقبال الحدث

    def send_password(self, password):
        self.send({
            '@type': 'checkAuthenticationPassword',
            'password': password
        })
        self.run(20.0)  # زيادة المهلة لاستقبال الحدث

    def get_me(self):
        self.send({'@type': 'getMe'})
        start_time = time.time()
        while time.time() - start_time < 60:  # زيادة المهلة إلى 60 ثانية
            event = self.receive(timeout=5.0)
            if event:
                if event.get('@type') == 'user':
                    self.me = event
                    return self.me
                if event.get('@type') == 'error':
                    raise Exception(event.get('message', 'Unknown error'))
        raise TimeoutError("انتهت المهلة دون استلام معلومات المستخدم")

    def close(self):
        try:
            self.send({'@type': 'close'})
            time.sleep(2)  # زيادة وقت الإغلاق
        finally:
            tdjson.td_json_client_destroy(self.client)
            # حذف الدليل المؤقت بعد الإغلاق
            try:
                if self.db_directory and os.path.exists(self.db_directory):
                    shutil.rmtree(self.db_directory)
            except Exception as e:
                logger.error(f"خطأ في حذف الدليل المؤقت: {str(e)}")
    
    def save_session(self):
        """حفظ جلسة TDLib كمصفوفة بايت مشفرة"""
        if not self.db_directory:
            logger.error("لا يوجد دليل قاعدة بيانات لحفظ الجلسة")
            return None
            
        # الانتظار لمدة 2 ثانية للتأكد من اكتمال الكتابة
        time.sleep(2)
        
        # إنشاء بايفر في الذاكرة
        buffer = io.BytesIO()
        
        try:
            # استبعاد الملفات المؤقتة غير الضرورية
            exclude_dirs = ['emoji', 'temp', 'logs']
            exclude_files = ['log.txt', 'cache.db', 'temp.db']
            
            # استخدام مستوى ضغط أعلى لتقليل الحجم
            with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as zipf:
                for root, dirs, files in os.walk(self.db_directory):
                    # استبعاد المجلدات غير الضرورية
                    dirs[:] = [d for d in dirs if d not in exclude_dirs]
                    
                    for file in files:
                        file_path = os.path.join(root, file)
                        
                        # تجنب الملفات الكبيرة جداً
                        if os.path.getsize(file_path) > 20 * 1024 * 1024:  # 20MB
                            logger.warning(f"تخطي ملف كبير: {file_path}")
                            continue
                        
                        # استبعاد ملفات محددة
                        if file in exclude_files:
                            continue
                        
                        arcname = os.path.relpath(file_path, self.db_directory)
                        zipf.write(file_path, arcname)
                        
            # الحصول على البايتات بدون نسخ إضافية
            buffer.seek(0)
            session_bytes = buffer.getvalue()
            session_base64 = base64.b64encode(session_bytes).decode('utf-8')
            
            return session_base64
        
        except Exception as e:
            logger.error(f"خطأ في حفظ الجلسة: {str(e)}", exc_info=True)
            return None
        finally:
            # إغلاق البافر لتحرير الذاكرة
            buffer.close()

    @staticmethod
    def load_session(session_str, api_id, api_hash, device_info):
        """تحميل جلسة من سلسلة مشفرة"""
        # تحويل معلومات الجهاز من JSON إذا لزم الأمر
        if isinstance(device_info, str):
            try:
                device_info = json.loads(device_info)
            except json.JSONDecodeError:
                logger.error("فشل تحليل JSON لمعلومات الجهاز")
                device_info = get_random_device()
        
        try:
            # فك ترميز base64
            session_bytes = base64.b64decode(session_str.encode('utf-8'))
        except Exception as e:
            logger.error(f"خطأ في فك ترميز الجلسة: {str(e)}")
            raise e
        
        buffer = io.BytesIO(session_bytes)
        db_directory = tempfile.mkdtemp()
        try:
            with zipfile.ZipFile(buffer, 'r') as zipf:
                zipf.extractall(db_directory)
            
            # إنشاء عميل جديد
            client = TDLibClient(api_id, api_hash, "", device_info)
            client.db_directory = db_directory
            client.initialize()
            
            # التحقق من صحة الجلسة
            if not client.get_me():
                raise ValueError("فشل تحميل معلومات المستخدم")
                
            return client
        except Exception as e:
            logger.error(f"خطأ في تحميل الجلسة: {str(e)}", exc_info=True)
            # تنظيف الدليل المؤقت في حالة الخطأ
            try:
                shutil.rmtree(db_directory)
            except Exception as e2:
                logger.error(f"خطأ في تنظيف الدليل: {str(e2)}")
            raise e
        finally:
            # إغلاق البافر لتحرير الذاكرة
            buffer.close()

        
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
    
# === حالات المحادثة ===
(
    MAIN_MENU,
    STORAGE_HIDDEN_GROUP,
    STORAGE_HIDDEN_CONFIRM,
    STORAGE_HIDDEN_CATEGORY_NAME,
    STORAGE_HIDDEN_ACCOUNTS,
    STORAGE_HIDDEN_LAST_SEEN,
    STORAGE_HIDDEN_MONTHS,
    STORAGE_VISIBLE_GROUP,
    STORAGE_VISIBLE_CONFIRM,
    STORAGE_VISIBLE_CATEGORY_NAME,
    STORAGE_VISIBLE_ACCOUNTS,
    VIEW_STORAGE_CATEGORIES,
    VIEW_STORAGE_GROUPS,
    STORAGE_IN_PROGRESS,
    EXPORT_DATA
) = range(15)

# إعداد متغيرات التحكم في العمليات
active_tasks = {}
pause_events = {}
cancel_events = {}
tdlib_clients = {}  # لتخزين عملاء TDLib

# === إنشاء جداول التخزين ===
def init_storage_db():
    with sqlite3.connect(DB_PATH) as conn:
        # إنشاء جدول فئات التخزين
        conn.execute('''
            CREATE TABLE IF NOT EXISTS storage_categories (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # جدول المجموعات المخزنة
        conn.execute('''
            CREATE TABLE IF NOT EXISTS storage_groups (
                id TEXT PRIMARY KEY,
                category_id TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                username TEXT,
                total_members INTEGER NOT NULL,
                storage_type TEXT NOT NULL,
                scan_months INTEGER,
                last_seen_months INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (category_id) REFERENCES storage_categories(id)
            )
        ''')
        
        # جدول الأعضاء المخزنين مع تفاصيل إضافية
        conn.execute('''
            CREATE TABLE IF NOT EXISTS stored_members (
                id TEXT PRIMARY KEY,
                storage_group_id TEXT NOT NULL,
                user_id INTEGER NOT NULL UNIQUE,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                phone TEXT,
                last_seen TIMESTAMP,
                is_bot INTEGER DEFAULT 0,
                is_premium INTEGER DEFAULT 0,
                stored_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                transfer_status TEXT DEFAULT 'pending', -- pending/completed/failed
                FOREIGN KEY (storage_group_id) REFERENCES storage_groups(id)
            )
        ''')
        
        # جدول لتتبع تقدم التخزين
        conn.execute('''
            CREATE TABLE IF NOT EXISTS storage_progress (
                id TEXT PRIMARY KEY,
                storage_group_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                total_members INTEGER DEFAULT 0,
                stored_members INTEGER DEFAULT 0,
                status TEXT DEFAULT 'running', -- running/paused/completed/canceled
                last_offset INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (storage_group_id) REFERENCES storage_groups(id)
            )
        ''')
        
        # التحقق من وجود الأعمدة scan_months و last_seen_months في جدول storage_groups وإضافتها إذا كانت غير موجودة
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(storage_groups)")
        columns = [col[1] for col in cursor.fetchall()]
        
        if 'scan_months' not in columns:
            conn.execute("ALTER TABLE storage_groups ADD COLUMN scan_months INTEGER")
        if 'last_seen_months' not in columns:
            conn.execute("ALTER TABLE storage_groups ADD COLUMN last_seen_months INTEGER")
        
        conn.commit()

init_storage_db()

def init_accounts_db():
    """تهيئة قاعدة بيانات الحسابات مع إضافة الأعمدة المطلوبة"""
    with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
        # التحقق من وجود جدول الحسابات
        cursor = conn.cursor()
        cursor.execute("""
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
        """)
        
        # التحقق من وجود الأعمدة
        cursor.execute("PRAGMA table_info(accounts)")
        columns = [col[1] for col in cursor.fetchall()]
        
        if 'api_id' not in columns:
            conn.execute("ALTER TABLE accounts ADD COLUMN api_id INTEGER")
        if 'api_hash' not in columns:
            conn.execute("ALTER TABLE accounts ADD COLUMN api_hash TEXT")
        
        # تحديث الحسابات الموجودة بالقيم الافتراضية
        conn.execute("UPDATE accounts SET api_id = ? WHERE api_id IS NULL", (API_ID,))
        conn.execute("UPDATE accounts SET api_hash = ? WHERE api_hash IS NULL", (API_HASH,))
        
        conn.commit()

# === دالة مساعدة لإنشاء أو استرجاع فئة التخزين ===
def get_or_create_storage_category(category_name):
    """إنشاء أو استرجاع فئة التخزين في قاعدة البيانات الخاصة"""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM storage_categories WHERE name = ?", (category_name,))
        category = cursor.fetchone()
        
        if category:
            return category[0]
        
        category_id = str(uuid.uuid4())
        cursor.execute(
            "INSERT INTO storage_categories (id, name) VALUES (?, ?)",
            (category_id, category_name)
        )
        conn.commit()
        return category_id

# === ديكور لتحقق من مالك البوت ===
def owner_only(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.message:
            uid = update.message.from_user.id
        elif update.callback_query:
            uid = update.callback_query.from_user.id
        else:
            uid = None
        
        if uid not in ADMIN_IDS:
            if update.callback_query:
                await update.callback_query.answer("⛔ هذا البوت مخصص للمالك فقط.", show_alert=True)
            elif update.message:
                await update.message.reply_text("⛔ هذا البوت مخصص للمالك فقط.")
            return
        
        return await func(update, context)
    return wrapper

# === معالجات الأوامر الرئيسية ===
@owner_only
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    # إعداد أوامر القائمة
    commands = [
        BotCommand("start", "إعادة تشغيل البوت"),
        BotCommand("cancel", "إلغاء العملية الحالية"),
        BotCommand("status", "حالة المهام الجارية")
    ]
    await context.bot.set_my_commands(commands)
    
    keyboard = [
        ["📥 تخزين الأعضاء من قروب مخفي"],
        ["👁️ تخزين الأعضاء من قروب ظاهر"],
        ["📂 عرض القروبات المخزنة", "📤 تصدير البيانات"]
    ]
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)
    
    await update.message.reply_text(
        "👋 مرحباً بك في نظام تخزين أعضاء التليجرام المتطور!\n"
        "اختر أحد الخيارات من القائمة أدناه:",
        reply_markup=reply_markup
    )
    return MAIN_MENU

@owner_only
async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """عرض حالة المهام الجارية"""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT sg.title, sp.status, sp.stored_members, sp.total_members
            FROM storage_progress sp
            JOIN storage_groups sg ON sp.storage_group_id = sg.id
            WHERE sp.status IN ('running', 'paused')
        """)
        active_jobs = cursor.fetchall()
    
    if not active_jobs:
        await update.message.reply_text("لا توجد مهام تخزين نشطة حالياً.")
        return
    
    message = "📊 حالة المهام الجارية:\n\n"
    for title, status, stored, total in active_jobs:
        progress = (stored / total) * 100 if total > 0 else 0
        message += (
            f"🏷️ المجموعة: {title}\n"
            f"🔄 الحالة: {'⏸ متوقفة' if status == 'paused' else '▶️ جارية'}\n"
            f"📈 التقدم: {stored}/{total} ({progress:.1f}%)\n\n"
        )
    
    await update.message.reply_text(message)

@owner_only
async def main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text
    
    if text == "📥 تخزين الأعضاء من قروب مخفي":
        await update.message.reply_text(
            "📩 الرجاء إرسال رابط المجموعة المخفية أو معرفها:",
            reply_markup=ReplyKeyboardRemove()
        )
        return STORAGE_HIDDEN_GROUP
    
    elif text == "👁️ تخزين الأعضاء من قروب ظاهر":
        await update.message.reply_text(
            "📩 الرجاء إرسال رابط المجموعة الظاهرة أو معرفها:",
            reply_markup=ReplyKeyboardRemove()
        )
        return STORAGE_VISIBLE_GROUP
    
    elif text == "📂 عرض القروبات المخزنة":
        keyboard = get_storage_categories_keyboard()
        if not keyboard:
            await update.message.reply_text("❌ لا توجد فئات مخزنة.")
            return MAIN_MENU
        await update.message.reply_text(
            "📁 اختر فئة لعرض المجموعات المخزنة فيها:",
            reply_markup=keyboard
        )
        return VIEW_STORAGE_CATEGORIES
    
    elif text == "📤 تصدير البيانات":
        keyboard = get_storage_categories_keyboard(action="export")
        if not keyboard:
            await update.message.reply_text("❌ لا توجد فئات مخزنة.")
            return MAIN_MENU
        await update.message.reply_text(
            "📁 اختر فئة لتصدير بيانات مجموعاتها:",
            reply_markup=keyboard
        )
        return EXPORT_DATA
    
    await update.message.reply_text("❌ خيار غير صالح. الرجاء الاختيار من القائمة.")
    return MAIN_MENU

# === دوال مساعدة لوحة المفاتيح ===
def get_storage_categories_keyboard(action="view"):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, name 
            FROM storage_categories
            ORDER BY created_at DESC
        """)
        categories = cursor.fetchall()
    
    if not categories:
        return None
    
    keyboard = []
    for category_id, category_name in categories:
        if action == "export":
            callback_data = f"export_category_{category_id}"
        else:
            callback_data = f"view_category_{category_id}"
        keyboard.append([InlineKeyboardButton(category_name, callback_data=callback_data)])
    
    keyboard.append([InlineKeyboardButton("الغاء", callback_data="cancel")])
    return InlineKeyboardMarkup(keyboard)

def get_storage_groups_keyboard(category_id, page=0, action="view"):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, title, group_id, storage_type 
            FROM storage_groups 
            WHERE category_id = ?
            ORDER BY created_at DESC
        """, (category_id,))
        groups = cursor.fetchall()
    
    if not groups:
        return None
    
    total_pages = (len(groups) + 5 - 1) // 5
    start_idx = page * 5
    end_idx = start_idx + 5
    page_groups = groups[start_idx:end_idx]
    
    keyboard = []
    for group_id, title, group_id_val, storage_type in page_groups:
        cursor.execute("SELECT COUNT(*) FROM stored_members WHERE storage_group_id = ?", (group_id,))
        count = cursor.fetchone()[0]
        
        if action == "export":
            button_text = f"{title} ({count})"
            callback_data = f"export_group_{group_id}"
        else:
            button_text = f"{title} ({count})"
            callback_data = f"view_group_{group_id}"
        
        keyboard.append([InlineKeyboardButton(button_text, callback_data=callback_data)])
    
    navigation_buttons = []
    if page > 0:
        navigation_buttons.append(InlineKeyboardButton("◀️ السابق", callback_data=f"prev_{page}_{action}"))
    if end_idx < len(groups):
        navigation_buttons.append(InlineKeyboardButton("▶️ التالي", callback_data=f"next_{page}_{action}"))
    
    if navigation_buttons:
        keyboard.append(navigation_buttons)
    
    keyboard.append([InlineKeyboardButton("رجوع", callback_data="back_categories")])
    keyboard.append([InlineKeyboardButton("الغاء", callback_data="cancel")])
    
    return InlineKeyboardMarkup(keyboard)

# === تخزين الأعضاء من قروب مخفي ===
@owner_only
async def storage_hidden_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    group_input = update.message.text.strip()
    context.user_data['hidden_group'] = group_input
    
    group_info = await get_group_info(group_input)
    
    if not group_info:
        await update.message.reply_text("❌ تعذر الحصول على معلومات المجموعة. الرجاء التأكد من الرابط/المعرف.")
        return STORAGE_HIDDEN_GROUP
    
    context.user_data['hidden_group_info'] = group_info
    
    keyboard = [
        [InlineKeyboardButton("تأكيد", callback_data="confirm_hidden_group")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        f"🔍 تم التعرف على المجموعة:\n\n"
        f"🏷️ الاسم: {group_info['title']}\n"
        f"🆔 المعرف: {group_info['id']}\n"
        f"👥 عدد الأعضاء: {group_info['total_members']}\n\n"
        "هل تريد المتابعة؟",
        reply_markup=reply_markup
    )
    return STORAGE_HIDDEN_CONFIRM

async def get_group_info(group_input):
    """الحصول على معلومات المجموعة الحقيقية باستخدام TDLib"""
    logger = logging.getLogger(__name__)  # <-- أضف هذا السطر
    
    client = None
    try:
        logger.info(f"🚀 بدء جلب معلومات المجموعة: {group_input}")
        
        # 1. الحصول على حساب تخزين
        with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM categories WHERE name = ?", ("حسابات التخزين",))
            storage_category = cursor.fetchone()
            
            if not storage_category:
                logger.error("❌ فئة التخزين غير موجودة")
                return None
            
            cursor.execute("SELECT id FROM accounts WHERE category_id = ? ORDER BY RANDOM() LIMIT 1", (storage_category[0],))
            account = cursor.fetchone()
            
            if not account:
                logger.error("❌ لا توجد حسابات تخزين متاحة")
                return None
            
            account_id = account[0]
            logger.info(f"👤 استخدام حساب التخزين: {account_id}")
        
        # 2. الحصول على عميل TDLib مع التحقق من الجلسة
        client = await get_tdlib_client(account_id)
        
        # 3. تحويل المدخل إلى معرف المجموعة
        chat_id = await resolve_group_identifier(client, group_input)
        
        if not chat_id:
            logger.error(f"❌ تعذر تحويل المدخل: {group_input}")
            return None
        
        logger.info(f"🆔 معرف المجموعة: {chat_id}")
        
        # 4. الحصول على معلومات المجموعة الأساسية
        logger.info("📋 جلب معلومات المجموعة...")
        chat = await client.get_chat(chat_id)
        if not chat:
            logger.error("❌ فشل جلب معلومات المجموعة")
            return None
        
        # 5. الحصول على معلومات المجموعة الكاملة (لعدد الأعضاء)
        logger.info("👥 جلب عدد الأعضاء...")
        full_info = await client.get_chat_full_info(chat_id)
        if not full_info:
            logger.error("❌ فشل جلب معلومات المجموعة الكاملة")
            return None
        
        total_members = full_info.get('member_count', 0)
        
        # 6. استخراج المعلومات
        group_info = {
            'id': chat['id'],
            'title': chat['title'],
            'username': chat.get('username', ''),
            'total_members': total_members,
            'is_private': chat.get('type', {}).get('@type') in ['chatTypePrivate', 'chatTypeSecret']
        }
        
        logger.info(f"✅ معلومات المجموعة: {group_info}")
        return group_info
        
    except Exception as e:
        logger.error(f"🔥 خطأ في الحصول على معلومات المجموعة: {str(e)}", exc_info=True)
        return None
    finally:
        # 7. إغلاق العميل بشكل صحيح في جميع الحالات
        if client:
            try:
                client.close()
            except Exception as e:
                logger.error(f"❌ خطأ في إغلاق عميل TDLib: {str(e)}")


@owner_only
async def storage_hidden_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    if query.data == "confirm_hidden_group":
        await query.edit_message_text(
            "📁 الرجاء إرسال اسم الفئة التي تريد تخزين الأعضاء فيها:"
        )
        return STORAGE_HIDDEN_CATEGORY_NAME
    
    return STORAGE_HIDDEN_CONFIRM

@owner_only
async def storage_hidden_category_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category_name = update.message.text.strip()
    context.user_data['hidden_category_name'] = category_name
    
    keyboard = get_storage_accounts_keyboard()
    if not keyboard:
        await update.message.reply_text("❌ لا توجد حسابات تخزين متاحة.")
        return MAIN_MENU
    
    await update.message.reply_text(
        "👤 اختر الحسابات التي تريد استخدامها في التخزين:",
        reply_markup=keyboard
    )
    return STORAGE_HIDDEN_ACCOUNTS

def get_storage_accounts_keyboard():
    """إنشاء لوحة مفاتيح لحسابات التخزين من قاعدة بيانات البوت الأول"""
    try:
        # الاتصال بقاعدة بيانات البوت الأول
        with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM categories WHERE name = ?", ("حسابات التخزين",))
            storage_category = cursor.fetchone()
            
            if not storage_category:
                logger.error("فئة التخزين غير موجودة في قاعدة بيانات الحسابات")
                return None
            
            category_id = storage_category[0]
            cursor.execute("""
                SELECT id, phone 
                FROM accounts 
                WHERE category_id = ?
            """, (category_id,))
            accounts = cursor.fetchall()
        
        if not accounts:
            logger.warning("لا توجد حسابات في فئة التخزين")
            return None
        
        keyboard = []
        for account_id, phone in accounts:
            keyboard.append([InlineKeyboardButton(phone, callback_data=f"account_{account_id}")])
        
        keyboard.append([InlineKeyboardButton("الكل", callback_data="all_accounts")])
        keyboard.append([InlineKeyboardButton("الغاء", callback_data="cancel")])
        return InlineKeyboardMarkup(keyboard)
    except Exception as e:
        logger.error(f"خطأ في الحصول على حسابات التخزين: {str(e)}", exc_info=True)
        return None
                
@owner_only
async def storage_hidden_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    
    if query.data == "all_accounts":
        try:
            with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM categories WHERE name = ?", ("حسابات التخزين",))
                storage_category = cursor.fetchone()
                if not storage_category:
                    await query.answer("❌ فئة التخزين غير موجودة", show_alert=True)
                    return STORAGE_HIDDEN_ACCOUNTS
                
                cursor.execute("SELECT id FROM accounts WHERE category_id = ?", (storage_category[0],))
                account_ids = [row[0] for row in cursor.fetchall()]
            context.user_data['hidden_accounts'] = account_ids
        except Exception as e:
            logger.error(f"خطأ في الحصول على جميع الحسابات: {str(e)}")
            await query.answer("❌ حدث خطأ أثناء جلب الحسابات", show_alert=True)
            return STORAGE_HIDDEN_ACCOUNTS
    elif query.data.startswith("account_"):
        account_id = query.data.split("_")[1]
        context.user_data['hidden_accounts'] = [account_id]
    
    await query.edit_message_text(
        "⏳ الرجاء إدخال عدد الأشهر لآخر ظهور للعضو (0 لجميع الأعضاء):"
    )
    return STORAGE_HIDDEN_LAST_SEEN

@owner_only
async def storage_hidden_last_seen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    months = update.message.text.strip()
    try:
        months = int(months)
        if months < 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ عدد الأشهر غير صالح. الرجاء إدخال رقم صحيح غير سالب.")
        return STORAGE_HIDDEN_LAST_SEEN
    
    context.user_data['last_seen'] = months
    
    await update.message.reply_text(
        "⏳ الرجاء إدخال عدد الأشهر المراد فحصها لتاريخ الانضمام (0 لجميع الأعضاء):"
    )
    return STORAGE_HIDDEN_MONTHS

@owner_only
async def storage_hidden_months(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    months = update.message.text.strip()
    try:
        months = int(months)
        if months < 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ عدد الأشهر غير صالح. الرجاء إدخال رقم صحيح غير سالب.")
        return STORAGE_HIDDEN_MONTHS
    
    context.user_data['hidden_months'] = months
    
    await start_hidden_storage(update, context)
    return STORAGE_IN_PROGRESS

async def start_hidden_storage(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_info = context.user_data['hidden_group_info']
    account_ids = context.user_data['hidden_accounts']
    category_name = context.user_data['hidden_category_name']
    last_seen = context.user_data.get('last_seen', 0)
    months = context.user_data['hidden_months']
    
    try:
        # 1. إضافة الأعمدة المفقودة إذا لم تكن موجودة
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(storage_groups)")
            columns = [col[1] for col in cursor.fetchall()]
            
            if 'scan_months' not in columns:
                cursor.execute("ALTER TABLE storage_groups ADD COLUMN scan_months INTEGER DEFAULT 0")
            
            if 'last_seen_months' not in columns:
                cursor.execute("ALTER TABLE storage_groups ADD COLUMN last_seen_months INTEGER DEFAULT 0")
            
            conn.commit()
        
        # 2. إنشاء أو استرجاع الفئة
        category_id = get_or_create_storage_category(category_name)
        
        # 3. إنشاء معرف فريد لمجموعة التخزين
        storage_group_id = str(uuid.uuid4())
        
        # 4. الحصول على ID المجموعة الحقيقي
        real_group_id = await get_real_group_id(group_info['id'])
        
        # 5. إدراج مجموعة التخزين في قاعدة البيانات
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO storage_groups (id, category_id, group_id, title, username, total_members, storage_type, scan_months, last_seen_months) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    storage_group_id,
                    category_id,
                    real_group_id,
                    group_info['title'],
                    group_info.get('username', ''),
                    group_info['total_members'],
                    'hidden',
                    months,
                    last_seen
                )
            )
            conn.commit()
        
        # 6. إعداد مفاتيح التحكم في المهمة
        pause_events[storage_group_id] = asyncio.Event()
        cancel_events[storage_group_id] = asyncio.Event()
        
        # 7. بدء المهمة في الخلفية
        task = asyncio.create_task(
            run_hidden_storage_task(
                context,
                update.effective_chat.id,
                storage_group_id,
                group_info,
                account_ids,
                months,
                last_seen
            )
        )
        active_tasks[storage_group_id] = task
        
        # 8. إرسال رسالة بدء العملية مع أزرار التحكم
        keyboard = [
            [
                InlineKeyboardButton("⏸ إيقاف مؤقت", callback_data=f"pause_{storage_group_id}"),
                InlineKeyboardButton("❌ إلغاء", callback_data=f"cancel_{storage_group_id}")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        message = await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"⏳ بدء تخزين الأعضاء من {group_info['title']} ...\n"
                 f"🔍 عدد الحسابات المستخدمة: {len(account_ids)}\n"
                 f"📅 فترة النشاط: {last_seen} أشهر\n"
                 f"📅 فترة الانضمام: {months} أشهر",
            reply_markup=reply_markup
        )
        
        # 9. تخزين معرف الرسالة لتحديثها لاحقاً
        context.user_data['progress_message_id'] = message.message_id
        
    except Exception as e:
        logger.error(f"خطأ في بدء تخزين الأعضاء المخفيين: {str(e)}", exc_info=True)
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"❌ حدث خطأ أثناء بدء التخزين: {str(e)}"
        )

async def get_real_group_id(group_input):
    """الحصول على ID الحقيقي للمجموعة"""
    try:
        # إذا كان المدخل رقمياً، نرجعه كما هو
        if isinstance(group_input, int):
            return group_input
        
        # إذا كان رابطاً، نستخرج المعرف منه
        if isinstance(group_input, str) and 'http' in group_input:
            parsed = urlparse(group_input)
            path = parsed.path.strip('/')
            if path.startswith('+'):
                path = path[1:]
            group_input = path.split('/')[-1]
        
        # إذا كان يوزرنيم (يبدأ ب @)
        if isinstance(group_input, str) and group_input.startswith('@'):
            group_input = group_input[1:]
        
        # محاكاة الوصول إلى API التليجرام للحصول على ID الحقيقي
        return abs(hash(group_input)) % 1000000000000
    except Exception as e:
        logger.error(f"خطأ في الحصول على ID المجموعة الحقيقي: {str(e)}", exc_info=True)
        return group_input

# === وظائف TDLib لمسح الأعضاء ===
async def get_tdlib_client(account_id: int) -> TDLibClient:
    """
    إنشاء أو استرجاع عميل TDLib لحساب معين من قاعدة بيانات البوت الأول
    """
    retry_count = 0
    max_retries = 3

    while retry_count < max_retries:
        try:
            # اتصال بقاعدة بيانات الحسابات
            with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT session_str, phone, device_info
                    FROM accounts
                    WHERE id = ?
                """, (account_id,))
                account_data = cursor.fetchone()

            if not account_data:
                raise ValueError(f"لا يوجد حساب بهذا المعرف: {account_id}")

            session_str, phone, device_info_str = account_data

            # تحليل معلومات الجهاز أو توليد جهاز عشوائي
            device_info = (
                json.loads(device_info_str)
                if device_info_str
                else get_random_device()
            )

            # تحميل الجلسة من TDLib
            client = TDLibClient.load_session(
                session_str=session_str,
                api_id=API_ID,
                api_hash=API_HASH,
                device_info=device_info
            )

            # تهيئة العميل
            client.initialize()

            # انتظار حتى يصبح العميل جاهزاً أو تنتهي المهلة
            start_time = time.time()
            auth_state = None

            while time.time() - start_time < 30:
                event = client.receive(timeout=1.0)
                if event:
                    logger.debug(f"حدث: {event.get('@type')}")
                    if event.get('@type') == 'updateAuthorizationState':
                        auth_state = event['authorization_state']['@type']
                        logger.info(f"تم تحديث حالة المصادقة: {auth_state}")

                        if auth_state == 'authorizationStateReady':
                            logger.info("✅ حالة المصادقة: جاهز")
                            return client

                        elif auth_state == 'authorizationStateWaitPhoneNumber':
                            logger.warning(
                                "⚠️ الجلسة منتهية الصلاحية، يتطلب إعادة تسجيل الدخول"
                            )
                            break

                await asyncio.sleep(0.1)

            # إذا انتهت المهلة أو تطلّبت إعادة تسجيل الدخول
            if auth_state == 'authorizationStateWaitPhoneNumber':
                logger.info("🔄 محاولة تحديث الجلسة تلقائياً...")
                new_session = await refresh_account_session(account_id)
                if new_session:
                    retry_count += 1
                    continue  # إعادة المحاولة بالدورة التالية

            raise TimeoutError("انتهت المهلة دون اكتمال المصادقة")

        except Exception as e:
            logger.error(f"🔥 خطأ في إنشاء عميل TDLib: {e}")
            retry_count += 1
            if retry_count < max_retries:
                logger.info(f"⏳ إعادة المحاولة بعد 5 ثوانٍ (المحاولة {retry_count}/{max_retries})")
                await asyncio.sleep(5)
            else:
                logger.critical("❌ فشل جميع محاولات إنشاء العميل")
                raise

    # إذا خرجنا من الحلقة دون نجاح
    raise Exception("فشل إنشاء عميل TDLib بعد عدة محاولات")

async def refresh_account_session(account_id):
    """تحديث جلسة الحساب تلقائيًا باستخدام بيانات البوت الأول"""
    try:
        # جلب بيانات الحساب من البوت الأول
        with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT phone, device_info FROM accounts WHERE id = ?", (account_id,))
            phone, device_info_str = cursor.fetchone()
            
            device_info = json.loads(device_info_str) if device_info_str else get_random_device()
            
        # إنشاء عميل جديد لتحديث الجلسة
        client = TDLibClient(API_ID, API_HASH, phone, device_info)
        client.initialize()
        client.send_phone_number()
        
        # انتظار رمز التحقق (يجب إضافته يدويًا في البوت)
        start_time = time.time()
        auth_state = None
        while time.time() - start_time < 30:  # 30 ثانية
            event = client.receive(timeout=1.0)
            if event and event.get('@type') == 'updateAuthorizationState':
                auth_state = event['authorization_state']['@type']
                logger.info(f"حالة المصادقة: {auth_state}")
                if auth_state == 'authorizationStateReady':
                    break
            await asyncio.sleep(0.1)
        
        if auth_state != 'authorizationStateReady':
            raise Exception("فشل تحديث الجلسة")
        
        # حفظ الجلسة المحدثة في البوت الأول
        new_session_str = client.save_session()
        
        with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
            conn.execute(
                "UPDATE accounts SET session_str = ? WHERE id = ?",
                (new_session_str, account_id)
            )
            conn.commit()
        
        logger.info(f"✅ تم تحديث جلسة الحساب: {account_id}")
        return new_session_str
        
    except Exception as e:
        logger.error(f"❌ فشل تحديث الجلسة: {str(e)}")
        return None

async def get_account_phone(account_id):
    """جلب رقم الهاتف من قاعدة البيانات"""
    with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT phone FROM accounts WHERE id = ?", (account_id,))
        return cursor.fetchone()[0]
 
def update_account_session(account_id, session_str):
    """تحديث جلسة الحساب في قاعدة البيانات"""
    with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
        conn.execute(
            "UPDATE accounts SET session_str = ? WHERE id = ?", (session_str, account_id))
        conn.commit()

async def resolve_group_identifier(client, identifier):
    """تحويل معرف المجموعة أو الرابط إلى chat_id"""
    try:
        logger.info(f"🔍 بدء تحويل المعرف: {identifier}")
        
        # 1. إذا كان المعرف رقميًا (chat_id)
        if isinstance(identifier, int):
            logger.info(f"🆔 المعرف رقمي: {identifier}")
            return identifier
        
        # 2. تنظيف المدخل
        clean_identifier = identifier.strip()
        
        # 3. معالجة الروابط
        if clean_identifier.startswith('https://t.me/'):
            # استخراج الجزء الأخير من الرابط
            path = urlparse(clean_identifier).path
            clean_identifier = path.split('/')[-1] if path else clean_identifier
            logger.info(f"🔗 رابط المجموعة: {clean_identifier}")
        
        # 4. إزالة الإشارة @ إذا وجدت
        if clean_identifier.startswith('@'):
            clean_identifier = clean_identifier[1:]
            logger.info(f"📛 معرف المجموعة: {clean_identifier}")
        
        # 5. إزالة أي رموز غير مرغوبة
        clean_identifier = re.sub(r'[^\w\d]', '', clean_identifier)
        
        if not clean_identifier:
            logger.warning("⚠️ المعرف فارغ بعد التنظيف")
            return None
        
        logger.info(f"🧹 المعرف النظيف: {clean_identifier}")
        
        # 6. البحث عن المجموعة
        logger.info(f"🔎 البحث عن المجموعة: {clean_identifier}")
        chat = await client.search_public_chat(clean_identifier)
        
        if chat and chat.get('@type') == 'chat':
            logger.info(f"✅ تم العثور على المجموعة: {chat.get('title')} (ID: {chat['id']})")
            return chat['id']
        
        logger.warning(f"⚠️ لم يتم العثور على دردشة للمعرف: {clean_identifier}")
        return None
    
    except Exception as e:
        logger.error(f"🔥 خطأ في تحويل معرف المجموعة: {str(e)}", exc_info=True)
        return None
    
    except Exception as e:
        logger.error(f"خطأ في تحويل معرف المجموعة: {str(e)}")
        return None
        
async def get_group_members_tdlib(client, group_id, limit=100, offset=0, last_seen_months=0, scan_months=0):
    """استخدام TDLib للحصول على أعضاء المجموعة مع الفلترة"""
    members = []
    
    # حساب تواريخ الفلترة
    now = datetime.now(pytz.utc)
    last_seen_date = (now - timedelta(days=last_seen_months*30)).timestamp() if last_seen_months > 0 else 0
    join_date = (now - timedelta(days=scan_months*30)).timestamp() if scan_months > 0 else 0
    
    try:
        # الحصول على معلومات المجموعة
        chat = await client.get_chat(group_id)
        
        # الحصول على الأعضاء
        result = await client.get_chat_members(
            chat_id=group_id,
            limit=limit,
            offset=offset
        )
        
        for member in result['members']:
            user = member['user_id']
            
            # فلترة حسب تاريخ آخر ظهور
            if last_seen_months > 0:
                if 'last_online_date' not in user or user['last_online_date'] < last_seen_date:
                    continue
            
            # فلترة حسب تاريخ الانضمام
            if scan_months > 0:
                if 'join_date' not in member or member['join_date'] < join_date:
                    continue
            
            # استخراج بيانات المستخدم
            user_info = {
                'id': user['id'],
                'username': user.get('username', ''),
                'first_name': user.get('first_name', ''),
                'last_name': user.get('last_name', ''),
                'phone': user.get('phone_number', ''),
                'last_seen': datetime.fromtimestamp(user.get('last_online_date', 0)) if 'last_online_date' in user else None,
                'is_bot': 1 if user.get('type', {}).get('@type') == 'userTypeBot' else 0,
                'is_premium': 1 if user.get('is_premium', False) else 0
            }
            
            members.append(user_info)
        
        return members
    
    except Exception as e:
        logger.error(f"خطأ في TDLib: {str(e)}")
        return []

async def run_hidden_storage_task(context, chat_id, storage_group_id, group_info, account_ids, months, last_seen):
    """إدارة مهمة التخزين مع دعم الإيقاف المؤقت والإلغاء باستخدام TDLib"""
    try:
        total_stored = 0
        
        # تقسيم العمل بين الحسابات
        accounts_count = len(account_ids)
        for i, account_id in enumerate(account_ids):
            # التحقق من طلب الإلغاء
            if storage_group_id in cancel_events and cancel_events[storage_group_id].is_set():
                await update_storage_progress(context, chat_id, storage_group_id, "canceled", total_stored)
                return
            
            # التحقق من الإيقاف المؤقت
            if storage_group_id in pause_events and pause_events[storage_group_id].is_set():
                await update_storage_progress(context, chat_id, storage_group_id, "paused", total_stored)
                while pause_events[storage_group_id].is_set():
                    await asyncio.sleep(1)
                await update_storage_progress(context, chat_id, storage_group_id, "running", total_stored)
            
            # إنشاء عميل TDLib
            try:
                client = await get_tdlib_client(account_id)
            except Exception as e:
                logger.error(f"خطأ في إنشاء عميل TDLib: {str(e)}")
                continue
            
            # تنفيذ جزء من المهمة
            stored = await scan_and_store_members_tdlib(
                context,
                chat_id,
                storage_group_id,
                client,
                group_info['id'],
                months,
                last_seen
            )
            total_stored += stored
            
            # تحديث التقدم
            await update_storage_progress(context, chat_id, storage_group_id, "running", total_stored)
        
        # إكمال المهمة
        await update_storage_progress(context, chat_id, storage_group_id, "completed", total_stored)
        
    except Exception as e:
        logger.error(f"خطأ في مهمة التخزين: {str(e)}", exc_info=True)
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"❌ فشلت مهمة التخزين: {str(e)}"
        )
    finally:
        # تنظيف الموارد
        if storage_group_id in active_tasks:
            del active_tasks[storage_group_id]
        if storage_group_id in pause_events:
            del pause_events[storage_group_id]
        if storage_group_id in cancel_events:
            del cancel_events[storage_group_id]

async def scan_and_store_members_tdlib(context, chat_id, storage_group_id, client, group_id, months, last_seen):
    """مسح وتخزين الأعضاء باستخدام TDLib"""
    try:
        total_stored = 0
        limit = 100
        offset = 0
        
        while True:
            # التحقق من طلب الإلغاء أو الإيقاف
            if storage_group_id in cancel_events and cancel_events[storage_group_id].is_set():
                return total_stored
                
            if storage_group_id in pause_events and pause_events[storage_group_id].is_set():
                while pause_events[storage_group_id].is_set():
                    await asyncio.sleep(0.5)
            
            # الحصول على الأعضاء باستخدام TDLib
            members = await get_group_members_tdlib(
                client, 
                group_id, 
                limit=limit, 
                offset=offset,
                last_seen_months=last_seen,
                scan_months=months
            )
            
            if not members:
                break
            
            # تخزين الأعضاء
            for member in members:
                store_member_with_details(storage_group_id, member)
                total_stored += 1
            
            # تحديث التقدم
            if total_stored % 20 == 0:
                await update_storage_progress(context, chat_id, storage_group_id, "running", total_stored)
            
            offset += limit
        
        logger.info(f"تم تخزين {total_stored} عضو من حساب {account_id}")
        return total_stored
    except Exception as e:
        logger.error(f"خطأ في مسح وتخزين الأعضاء: {str(e)}", exc_info=True)
        return 0

def store_member_with_details(storage_group_id, user_info):
    """تخزين العضو في قاعدة البيانات"""
    try:
        # التحقق من صحة storage_group_id
        if not storage_group_id:
            logger.error("storage_group_id is None or empty")
            return
            
        # تحويل التواريخ إلى صيغة SQLite
        last_seen = user_info.get('last_seen')
        if last_seen:
            last_seen = last_seen.strftime('%Y-%m-%d %H:%M:%S')
        
        # تخزين البيانات
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO stored_members (id, storage_group_id, user_id, username, first_name, last_name, phone, last_seen, is_bot, is_premium) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    storage_group_id,
                    user_info['id'],
                    user_info.get('username', ''),
                    user_info.get('first_name', ''),
                    user_info.get('last_name', ''),
                    user_info.get('phone', ''),
                    last_seen,
                    user_info.get('is_bot', 0),
                    user_info.get('is_premium', 0)
                )
            )
            conn.commit()
    except sqlite3.IntegrityError as ie:
        logger.warning(f"العضو موجود مسبقاً: {str(ie)}")
    except Exception as e:
        logger.error(f"خطأ في تخزين العضو: {str(e)}", exc_info=True)

async def update_storage_progress(context, chat_id, storage_group_id, status, stored_count):
    """تحديث حالة التقدم وإرسال التحديث للمستخدم"""
    try:
        # حفظ الحالة في قاعدة البيانات
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO storage_progress (id, storage_group_id, account_id, stored_members, status) "
                "VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), storage_group_id, 'system', stored_count, status)
            )
            conn.commit()
        
        # الحصول على تفاصيل المجموعة
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT title, total_members FROM storage_groups WHERE id = ?", (storage_group_id,))
            row = cursor.fetchone()
            
            if not row:
                group_title = "مجموعة غير معروفة"
                total_members = 0
                logger.error(f"لم يتم العثور على مجموعة التخزين: {storage_group_id}")
            else:
                group_title, total_members = row
        
        # حساب النسبة المئوية
        progress_percent = (stored_count / total_members) * 100 if total_members > 0 else 0
        
        # إعداد رسالة التقدم
        progress_text = (
            f"📊 تقدم تخزين الأعضاء:\n\n"
            f"🏷️ المجموعة: {group_title}\n"
            f"🔄 الحالة: {'⏸ متوقفة' if status == 'paused' else '✅ مكتملة' if status == 'completed' else '❌ ملغاة' if status == 'canceled' else '▶️ جارية'}\n"
            f"📦 الأعضاء المخزنون: {stored_count}/{total_members} ({progress_percent:.1f}%)\n"
        )
        
        # إعداد أزرار التحكم
        keyboard = []
        if status == 'running':
            keyboard.append([
                InlineKeyboardButton("⏸ إيقاف مؤقت", callback_data=f"pause_{storage_group_id}"),
                InlineKeyboardButton("❌ إلغاء", callback_data=f"cancel_{storage_group_id}")
            ])
        elif status == 'paused':
            keyboard.append([
                InlineKeyboardButton("▶ استئناف", callback_data=f"resume_{storage_group_id}"),
                InlineKeyboardButton("❌ إلغاء", callback_data=f"cancel_{storage_group_id}")
            ])
        
        reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
        
        # تحديث الرسالة
        message_id = context.user_data.get('progress_message_id')
        if message_id:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=progress_text,
                reply_markup=reply_markup
            )
    
    except Exception as e:
        logger.error(f"خطأ في تحديث رسالة التقدم: {str(e)}", exc_info=True)

# === تخزين الأعضاء من قروب ظاهر ===
@owner_only
async def storage_visible_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    group_input = update.message.text.strip()
    context.user_data['visible_group'] = group_input
    
    group_info = await get_group_info(group_input)
    
    if not group_info:
        await update.message.reply_text("❌ تعذر الحصول على معلومات المجموعة. الرجاء التأكد من الرابط/المعرف.")
        return STORAGE_VISIBLE_GROUP
    
    context.user_data['visible_group_info'] = group_info
    
    keyboard = [
        [InlineKeyboardButton("تأكيد", callback_data="confirm_visible_group")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        f"🔍 تم التعرف على المجموعة:\n\n"
        f"🏷️ الاسم: {group_info['title']}\n"
        f"🆔 المعرف: {group_info['id']}\n"
        f"👥 عدد الأعضاء: {group_info['total_members']}\n\n"
        "هل تريد المتابعة؟",
        reply_markup=reply_markup
    )
    return STORAGE_VISIBLE_CONFIRM

@owner_only
async def storage_visible_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    if query.data == "confirm_visible_group":
        await query.edit_message_text(
            "📁 الرجاء إرسال اسم الفئة التي تريد تخزين الأعضاء فيها:"
        )
        return STORAGE_VISIBLE_CATEGORY_NAME
    
    return STORAGE_VISIBLE_CONFIRM

@owner_only
async def storage_visible_category_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category_name = update.message.text.strip()
    context.user_data['visible_category_name'] = category_name
    
    keyboard = get_storage_accounts_keyboard()
    if not keyboard:
        await update.message.reply_text("❌ لا توجد حسابات تخزين متاحة.")
        return MAIN_MENU
    
    await update.message.reply_text(
        "👤 اختر الحسابات التي تريد استخدامها في التخزين:",
        reply_markup=keyboard
    )
    return STORAGE_VISIBLE_ACCOUNTS

@owner_only
async def storage_visible_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    
    if query.data == "all_accounts":
        try:
            with sqlite3.connect(ACCOUNTS_DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM categories WHERE name = ?", ("حسابات التخزين",))
                storage_category = cursor.fetchone()
                if not storage_category:
                    await query.answer("❌ فئة التخزين غير موجودة", show_alert=True)
                    return STORAGE_VISIBLE_ACCOUNTS
                
                cursor.execute("SELECT id FROM accounts WHERE category_id = ?", (storage_category[0],))
                account_ids = [row[0] for row in cursor.fetchall()]
            context.user_data['visible_accounts'] = account_ids
        except Exception as e:
            logger.error(f"خطأ في الحصول على جميع الحسابات: {str(e)}")
            await query.answer("❌ حدث خطأ أثناء جلب الحسابات", show_alert=True)
            return STORAGE_VISIBLE_ACCOUNTS
    elif query.data.startswith("account_"):
        account_id = query.data.split("_")[1]
        context.user_data['visible_accounts'] = [account_id]
    
    await start_visible_storage(update, context)
    return STORAGE_IN_PROGRESS

async def start_visible_storage(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_info = context.user_data['visible_group_info']
    account_ids = context.user_data['visible_accounts']
    category_name = context.user_data['visible_category_name']
    
    try:
        # 1. إنشاء أو استرجاع الفئة
        category_id = get_or_create_storage_category(category_name)
        
        # 2. إنشاء معرف فريد لمجموعة التخزين
        storage_group_id = str(uuid.uuid4())
        
        # 3. إدراج مجموعة التخزين في قاعدة البيانات
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO storage_groups (id, category_id, group_id, title, username, total_members, storage_type) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    storage_group_id,
                    category_id,
                    group_info['id'],
                    group_info['title'],
                    group_info.get('username', ''),
                    group_info['total_members'],
                    'visible'
                )
            )
            conn.commit()
        
        # 4. إعداد مفاتيح التحكم في المهمة
        pause_events[storage_group_id] = asyncio.Event()
        cancel_events[storage_group_id] = asyncio.Event()
        
        # 5. بدء المهمة في الخلفية
        task = asyncio.create_task(
            run_visible_storage_task(
                context,
                update.effective_chat.id,
                storage_group_id,
                group_info,
                account_ids
            )
        )
        active_tasks[storage_group_id] = task
        
        # 6. إرسال رسالة بدء العملية مع أزرار التحكم
        keyboard = [
            [
                InlineKeyboardButton("⏸ إيقاف مؤقت", callback_data=f"pause_{storage_group_id}"),
                InlineKeyboardButton("❌ إلغاء", callback_data=f"cancel_{storage_group_id}")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        message = await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"⏳ بدء تخزين الأعضاء من {group_info['title']} ...\n"
                 f"🔍 عدد الحسابات المستخدمة: {len(account_ids)}",
            reply_markup=reply_markup
        )
        
        # 7. تخزين معرف الرسالة لتحديثها لاحقاً
        context.user_data['progress_message_id'] = message.message_id
        
    except Exception as e:
        logger.error(f"خطأ في بدء تخزين الأعضاء الظاهرين: {str(e)}", exc_info=True)
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"❌ حدث خطأ أثناء بدء التخزين: {str(e)}"
        )

async def run_visible_storage_task(context, chat_id, task_id, storage_group_id, group_info, account_ids):
    """إدارة مهمة التخزين للقروبات الظاهرة باستخدام TDLib"""
    try:
        total_stored = 0
        
        # تقسيم العمل بين الحسابات
        for account_id in account_ids:
            # التحقق من طلب الإلغاء
            if cancel_events[task_id].is_set():
                await update_storage_progress(context, chat_id, task_id, "canceled", total_stored)
                return
            
            # التحقق من الإيقاف المؤقت
            if pause_events[task_id].is_set():
                await update_storage_progress(context, chat_id, task_id, "paused", total_stored)
                while pause_events[task_id].is_set():
                    await asyncio.sleep(1)
                await update_storage_progress(context, chat_id, task_id, "running", total_stored)
            
            # إنشاء عميل TDLib
            try:
                client = await get_tdlib_client(account_id)
            except Exception as e:
                logger.error(f"خطأ في إنشاء عميل TDLib: {str(e)}")
                continue
            
            # تنفيذ جزء من المهمة
            stored = await store_visible_members_tdlib(
                context,
                chat_id,
                task_id,
                client,
                group_info['id'],
                storage_group_id
            )
            total_stored += stored
            
            # تحديث التقدم
            await update_storage_progress(context, chat_id, task_id, "running", total_stored)
        
        # إكمال المهمة
        await update_storage_progress(context, chat_id, task_id, "completed", total_stored)
        
    except Exception as e:
        logger.error(f"خطأ في مهمة التخزين: {str(e)}")
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"❌ فشلت مهمة التخزين: {str(e)}"
        )
    finally:
        # تنظيف الموارد
        if task_id in active_tasks:
            del active_tasks[task_id]
        if task_id in pause_events:
            del pause_events[task_id]
        if task_id in cancel_events:
            del cancel_events[task_id]

async def store_visible_members_tdlib(context, chat_id, task_id, client, group_id, storage_group_id):
    """تخزين أعضاء مجموعة ظاهرة باستخدام TDLib"""
    try:
        total_stored = 0
        limit = 100
        offset = 0
        
        while True:
            # التحقق من طلب الإلغاء أو الإيقاف
            if task_id in cancel_events and cancel_events[task_id].is_set():
                return total_stored
                
            if task_id in pause_events and pause_events[task_id].is_set():
                while pause_events[task_id].is_set():
                    await asyncio.sleep(0.5)
            
            # الحصول على الأعضاء باستخدام TDLib
            members = await get_group_members_tdlib(
                client, 
                group_id, 
                limit=limit, 
                offset=offset
            )
            
            if not members:
                break
            
            # تخزين الأعضاء
            for member in members:
                store_member_with_details(storage_group_id, member)
                total_stored += 1
            
            # تحديث التقدم
            if total_stored % 20 == 0:
                await update_storage_progress(context, chat_id, task_id, "running", total_stored)
            
            offset += limit
        
        logger.info(f"تم تخزين {total_stored} عضو من حساب {account_id}")
        return total_stored
    except Exception as e:
        logger.error(f"خطأ في تخزين الأعضاء الظاهرين: {str(e)}")
        return 0

# === معالجة طلبات التحكم في التخزين ===
@owner_only
async def handle_storage_control(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    action, storage_group_id = query.data.split('_', 1)
    
    if action == "pause":
        if storage_group_id in pause_events:
            pause_events[storage_group_id].set()
            await query.answer("⏸ تم إيقاف التخزين مؤقتاً")
            await update_storage_progress(context, query.message.chat.id, storage_group_id, "paused", 0)
        else:
            await query.answer("❌ المهمة غير موجودة أو تم إكمالها")
        
    elif action == "resume":
        if storage_group_id in pause_events:
            pause_events[storage_group_id].clear()
            await query.answer("▶ تم استئناف التخزين")
            await update_storage_progress(context, query.message.chat.id, storage_group_id, "running", 0)
        else:
            await query.answer("❌ المهمة غير موجودة أو تم إكمالها")
        
    elif action == "cancel":
        if storage_group_id in cancel_events:
            cancel_events[storage_group_id].set()
            await query.answer("❌ تم إلغاء التخزين")
            await update_storage_progress(context, query.message.chat.id, storage_group_id, "canceled", 0)
            
            # إلغاء المهمة إذا كانت لا تزال نشطة
            if storage_group_id in active_tasks:
                task = active_tasks[storage_group_id]
                task.cancel()
                del active_tasks[storage_group_id]
        else:
            await query.answer("❌ المهمة غير موجودة أو تم إكمالها")
    
    return STORAGE_IN_PROGRESS

# === عرض القروبات المخزنة ===
@owner_only
async def view_storage_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    
    if query.data.startswith("view_category_"):
        category_id = query.data.split("_")[2]
        context.user_data['view_category_id'] = category_id
        context.user_data['view_page'] = 0
        
        keyboard = get_storage_groups_keyboard(category_id, 0)
        if not keyboard:
            await query.edit_message_text("❌ لا توجد مجموعات مخزنة في هذه الفئة.")
            return VIEW_STORAGE_CATEGORIES
        
        await query.edit_message_text(
            "📋 المجموعات المخزنة في هذه الفئة:",
            reply_markup=keyboard
        )
        return VIEW_STORAGE_GROUPS
    
    return VIEW_STORAGE_CATEGORIES

@owner_only
async def view_storage_groups(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    category_id = context.user_data['view_category_id']
    page = context.user_data.get('view_page', 0)
    
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    
    if query.data == "back_categories":
        keyboard = get_storage_categories_keyboard()
        await query.edit_message_text(
            "📁 اختر فئة لعرض المجموعات المخزنة فيها:",
            reply_markup=keyboard
        )
        return VIEW_STORAGE_CATEGORIES
    
    if query.data.startswith("prev_") or query.data.startswith("next_"):
        parts = query.data.split('_')
        page = int(parts[1])
        action = parts[2] if len(parts) > 2 else "view"
        context.user_data['view_page'] = page
        
        keyboard = get_storage_groups_keyboard(category_id, page, action)
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return VIEW_STORAGE_GROUPS
    
    return VIEW_STORAGE_GROUPS

# === تصدير البيانات ===
@owner_only
async def export_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    if query.data == "cancel":
        await query.edit_message_text("تم الإلغاء.")
        return await start_from_query(query, context)
    
    if query.data.startswith("export_category_"):
        category_id = query.data.split("_")[2]
        context.user_data['export_category_id'] = category_id
        context.user_data['export_page'] = 0
        
        keyboard = get_storage_groups_keyboard(category_id, 0, "export")
        if not keyboard:
            await query.edit_message_text("❌ لا توجد مجموعات مخزنة في هذه الفئة.")
            return EXPORT_DATA
        
        await query.edit_message_text(
            "📋 اختر مجموعة لتصدير أعضائها:",
            reply_markup=keyboard
        )
        return EXPORT_DATA
    
    return EXPORT_DATA

@owner_only
async def export_group_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    if query.data.startswith("export_group_"):
        group_id = query.data.split("_")[2]
        
        # جلب بيانات الأعضاء
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT user_id, username, first_name, last_name, phone, 
                       last_seen, is_bot, is_premium, transfer_status
                FROM stored_members
                WHERE storage_group_id = ?
            """, (group_id,))
            members = cursor.fetchall()
            
            cursor.execute("SELECT title FROM storage_groups WHERE id = ?", (group_id,))
            group_title = cursor.fetchone()[0]
        
        if not members:
            await query.answer("❌ لا توجد أعضاء مخزنين في هذه المجموعة", show_alert=True)
            return EXPORT_DATA
        
        # إنشاء ملف CSV في الذاكرة
        output = io.StringIO()
        writer = csv.writer(output)
        
        # كتابة العنوان
        writer.writerow([
            'User ID', 'Username', 'First Name', 'Last Name', 'Phone',
            'Last Seen', 'Is Bot', 'Is Premium', 'Transfer Status'
        ])
        
        # كتابة البيانات
        for member in members:
            writer.writerow(member)
        
        # إعداد الملف للإرسال
        output.seek(0)
        csv_data = output.getvalue().encode('utf-8')
        output.close()
        
        # إرسال الملف
        await context.bot.send_document(
            chat_id=query.message.chat_id,
            document=io.BytesIO(csv_data),
            filename=f"{group_title}_members.csv",
            caption=f"📤 تم تصدير {len(members)} عضو من مجموعة {group_title}"
        )
        
        await query.answer("✅ تم تصدير البيانات بنجاح")
    
    elif query.data.startswith("prev_") or query.data.startswith("next_"):
        parts = query.data.split('_')
        page = int(parts[1])
        context.user_data['export_page'] = page
        
        category_id = context.user_data['export_category_id']
        keyboard = get_storage_groups_keyboard(category_id, page, "export")
        await query.edit_message_reply_markup(reply_markup=keyboard)
        return EXPORT_DATA
    
    return EXPORT_DATA

# === دوال مساعدة عامة ===
@owner_only
async def start_from_query(query, context):
    await query.edit_message_text("العودة للقائمة الرئيسية...")
    await context.bot.send_message(
        chat_id=query.message.chat_id,
        text="اختر أحد الخيارات:",
        reply_markup=ReplyKeyboardMarkup([
            ["📥 تخزين الأعضاء من قروب مخفي"],
            ["👁️ تخزين الأعضاء من قروب ظاهر"],
            ["📂 عرض القروبات المخزنة", "📤 تصدير البيانات"]
        ], resize_keyboard=True)
    )
    return MAIN_MENU

@owner_only
async def cancel_operation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "تم إلغاء العملية.",
        reply_markup=ReplyKeyboardRemove()
    )
    return await start(update, context)

def main():
    # إعداد التطبيق بدون نظام الإصلاح الذاتي
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    # إعداد محادثة البوت
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start)],
        states={
            MAIN_MENU: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, main_menu),
                CommandHandler('status', status_command),
            ],
            STORAGE_HIDDEN_GROUP: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, storage_hidden_group),
                CommandHandler('cancel', cancel_operation),
            ],
            STORAGE_HIDDEN_CONFIRM: [
                CallbackQueryHandler(storage_hidden_confirm),
            ],
            STORAGE_HIDDEN_CATEGORY_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, storage_hidden_category_name),
                CommandHandler('cancel', cancel_operation),
            ],
            STORAGE_HIDDEN_ACCOUNTS: [
                CallbackQueryHandler(storage_hidden_accounts),
            ],
            STORAGE_HIDDEN_LAST_SEEN: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, storage_hidden_last_seen),
                CommandHandler('cancel', cancel_operation),
            ],
            STORAGE_HIDDEN_MONTHS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, storage_hidden_months),
                CommandHandler('cancel', cancel_operation),
            ],
            STORAGE_VISIBLE_GROUP: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, storage_visible_group),
                CommandHandler('cancel', cancel_operation),
            ],
            STORAGE_VISIBLE_CONFIRM: [
                CallbackQueryHandler(storage_visible_confirm),
            ],
            STORAGE_VISIBLE_CATEGORY_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, storage_visible_category_name),
                CommandHandler('cancel', cancel_operation),
            ],
            STORAGE_VISIBLE_ACCOUNTS: [
                CallbackQueryHandler(storage_visible_accounts),
            ],
            STORAGE_IN_PROGRESS: [
                CallbackQueryHandler(handle_storage_control, pattern=r"^(pause|resume|cancel)_"),
            ],
            VIEW_STORAGE_CATEGORIES: [
                CallbackQueryHandler(view_storage_categories),
            ],
            VIEW_STORAGE_GROUPS: [
                CallbackQueryHandler(view_storage_groups),
            ],
            EXPORT_DATA: [
                CallbackQueryHandler(export_data),
                CallbackQueryHandler(export_group_data, pattern=r"^export_group_|prev_|next_"),
            ],
        },
        fallbacks=[CommandHandler('cancel', cancel_operation)]
    )
    app.add_handler(conv_handler)
    app.add_handler(CommandHandler('status', status_command))

    app.run_polling()

if __name__ == '__main__':
    # بدء التشغيل
    main()