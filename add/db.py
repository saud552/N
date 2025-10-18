import sqlite3
import uuid
from .config import DB_PATH, logger

# Single shared connection
_db_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_db_conn.row_factory = sqlite3.Row


def get_connection() -> sqlite3.Connection:
    return _db_conn


def init_db() -> None:
    cursor = _db_conn.cursor()
    # categories table
    cursor.execute(
        '''
        CREATE TABLE IF NOT EXISTS categories (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        '''
    )
    # accounts table
    cursor.execute(
        '''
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
        '''
    )
    # ensure storage category exists
    cursor.execute(
        'INSERT OR IGNORE INTO categories (id, name) VALUES (?, ?)',
        (str(uuid.uuid4()), 'حسابات التخزين'),
    )
    _db_conn.commit()
    logger.debug('Database initialized and storage category ensured.')
