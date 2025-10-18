import os
import io
import json
import time
import shutil
import base64
import zipfile
import ctypes
import tempfile
import asyncio
from typing import Optional

from .config import API_ID, API_HASH, TDLIB_PATH, logger

# Ensure TDLib is present and load it
if not os.path.exists(TDLIB_PATH):
    logger.error(f"المكتبة غير موجودة في المسار المتوقع: {TDLIB_PATH}")
    logger.error("تأكد من أنك نسخت libtdjson.so إلى مجلد /data/data/com.termux/files/usr/lib/")
    raise SystemExit(1)

try:
    tdjson = ctypes.CDLL(TDLIB_PATH)
    logger.info(f"تم تحميل مكتبة TDLib من: {TDLIB_PATH}")
except OSError as e:
    logger.error(f"فشل تحميل مكتبة TDLib: {e}")
    raise SystemExit(1)

# Define TDLib functions signatures
tdjson.td_json_client_create.restype = ctypes.c_void_p
tdjson.td_json_client_create.argtypes = []

tdjson.td_json_client_destroy.restype = None
tdjson.td_json_client_destroy.argtypes = [ctypes.c_void_p]

tdjson.td_json_client_send.restype = None
tdjson.td_json_client_send.argtypes = [ctypes.c_void_p, ctypes.c_char_p]

tdjson.td_json_client_receive.restype = ctypes.c_char_p
tdjson.td_json_client_receive.argtypes = [ctypes.c_void_p, ctypes.c_double]


class TDLibClient:
    def __init__(self, api_id: int, api_hash: str, device_info: dict, phone: Optional[str] = None, db_directory: Optional[str] = None):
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

    def send(self, query: dict) -> None:
        query_str = json.dumps(query).encode('utf-8')
        tdjson.td_json_client_send(self.client, query_str)

    def receive(self, timeout: float = 10.0):
        result = tdjson.td_json_client_receive(self.client, ctypes.c_double(timeout))
        if result:
            return json.loads(result.decode('utf-8'))
        return None

    async def _event_loop(self):
        logger.debug('Starting TDLib event loop.')
        while True:
            try:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event:
                    logger.debug(f"Event received: {event.get('@type')}")
                    if event.get('@type') == 'updateAuthorizationState':
                        self.auth_state = event['authorization_state']['@type']
                        logger.info(f"Authorization state updated: {self.auth_state}")
                        self.auth_event.set()
            except Exception as exc:
                logger.error(f"Error in event loop: {exc}")
                break
            await asyncio.sleep(0.01)

    async def _wait_for_state(self, expected_state: str, timeout: float = 30.0) -> bool:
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

    async def start(self) -> None:
        if not self.loop_task:
            self.loop_task = asyncio.create_task(self._event_loop())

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
        }
        self.send(params)

        if not await self._wait_for_state('authorizationStateWaitEncryptionKey'):
            raise Exception('Failed to get authorizationStateWaitEncryptionKey')

        self.send({'@type': 'checkDatabaseEncryptionKey', 'encryption_key': ''})

    async def login(self) -> None:
        await self.start()

        if self.auth_state == 'authorizationStateReady':
            logger.info('Client is already authorized.')
            await self.get_me()
            return

        if await self._wait_for_state('authorizationStateWaitPhoneNumber', timeout=15):
            self.send({'@type': 'setAuthenticationPhoneNumber', 'phone_number': self.phone})

        if await self._wait_for_state('authorizationStateWaitCode', timeout=15):
            return

        if self.auth_state == 'authorizationStateReady':
            await self.get_me()

    async def send_code(self, code: str) -> None:
        self.send({'@type': 'checkAuthenticationCode', 'code': str(code)})
        await self._wait_for_state('authorizationStateReady', timeout=20)
        if self.auth_state != 'authorizationStateReady':
            if self.auth_state != 'authorizationStateWaitPassword':
                raise Exception(f"Failed to login with code. Current state: {self.auth_state}")

    async def send_password(self, password: str) -> None:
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

    async def close(self) -> None:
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
                except Exception as exc:
                    logger.error(f"Error removing temp directory: {exc}")

    def save_session(self) -> Optional[str]:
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
    async def load_session(session_str: str, api_id: int, api_hash: str, device_info: dict):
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
            raise Exception('Session is invalid or expired.')

        await client.get_me()
        return client

    # Additional helpers
    async def search_public_chat(self, username: str):
        self.send({'@type': 'searchPublicChat', 'username': username})
        async with asyncio.timeout(10):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'chat':
                    return event
                elif event and event.get('@type') == 'error':
                    return None

    async def get_chat(self, chat_id: int):
        self.send({'@type': 'getChat', 'chat_id': chat_id})
        async with asyncio.timeout(10):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'chat':
                    return event
                elif event and event.get('@type') == 'error':
                    return None

    async def get_supergroup_full_info(self, supergroup_id: int):
        self.send({'@type': 'getSupergroupFullInfo', 'supergroup_id': supergroup_id})
        async with asyncio.timeout(10):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'supergroupFullInfo':
                    return event
                elif event and event.get('@type') == 'error':
                    return None

    async def get_supergroup_members(self, supergroup_id: int, offset: int = 0, limit: int = 200, filter={'@type': 'supergroupMembersFilterRecent'}):
        self.send({
            '@type': 'getSupergroupMembers',
            'supergroup_id': supergroup_id,
            'filter': filter,
            'offset': offset,
            'limit': limit,
        })
        async with asyncio.timeout(20):
            while True:
                event = await asyncio.to_thread(self.receive, 1.0)
                if event and event.get('@type') == 'chatMembers':
                    return event['members']
                elif event and event.get('@type') == 'error':
                    logger.error(f"Error getting members: {event['message']}")
                    return []
