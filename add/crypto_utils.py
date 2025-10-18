import base64
import hashlib
from Crypto.Cipher import AES
from Crypto.Protocol.KDF import PBKDF2
from Crypto.Util.Padding import pad, unpad
from .config import PASSPHRASE, SALT, logger

_KEY_CACHE = None


def _get_encryption_key() -> bytes:
    global _KEY_CACHE
    if _KEY_CACHE is None:
        _KEY_CACHE = PBKDF2(
            PASSPHRASE,
            SALT,
            dkLen=32,
            count=100000,
            prf=lambda p, s: hashlib.sha256(p + s).digest(),
        )
    return _KEY_CACHE


def encrypt_session(session_bytes: bytes) -> str:
    try:
        key = _get_encryption_key()
        cipher = AES.new(key, AES.MODE_CBC)
        ciphertext = cipher.encrypt(pad(session_bytes, AES.block_size))
        payload = cipher.iv + ciphertext
        return base64.b64encode(payload).decode('utf-8')
    except Exception as exc:
        logger.error(f"خطأ في تشفير الجلسة: {exc}")
        raise


def decrypt_session(enc: str) -> bytes:
    try:
        key = _get_encryption_key()
        encrypted = base64.b64decode(enc.encode('utf-8'))
        if len(encrypted) < 16:
            raise ValueError('البيانات المشفرة أقصر من الطول المتوقع')
        iv = encrypted[:16]
        ct = encrypted[16:]
        cipher = AES.new(key, AES.MODE_CBC, iv=iv)
        return unpad(cipher.decrypt(ct), AES.block_size)
    except Exception as exc:
        logger.error(f"خطأ في فك تشفير الجلسة: {exc}")
        raise
