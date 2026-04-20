import os
import sqlite3
from datetime import datetime
from contextlib import contextmanager

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.path.join(_BASE_DIR, 'news.db')

def get_db_connection():
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn

@contextmanager
def get_db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()

def init_db():
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS news (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                url TEXT UNIQUE NOT NULL,
                content TEXT NOT NULL,
                summary TEXT,
                published_date DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'pending',
                favorite INTEGER DEFAULT 0,
                tags TEXT DEFAULT '',
                category TEXT DEFAULT '未分类',
                read_time INTEGER DEFAULT 0,
                quality_score INTEGER DEFAULT 0
            )
        ''')
        try:
            cursor.execute('ALTER TABLE news ADD COLUMN favorite INTEGER DEFAULT 0')
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute('ALTER TABLE news ADD COLUMN tags TEXT DEFAULT \'\'')
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute('ALTER TABLE news ADD COLUMN category TEXT DEFAULT \'未分类\'')
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute('ALTER TABLE news ADD COLUMN read_time INTEGER DEFAULT 0')
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute('ALTER TABLE news ADD COLUMN quality_score INTEGER DEFAULT 0')
        except sqlite3.OperationalError:
            pass
        conn.commit()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS news_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                url TEXT UNIQUE NOT NULL,
                source_type TEXT DEFAULT 'rss',
                last_fetched DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                enabled INTEGER DEFAULT 1
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        conn.commit()

# 与 qwen_client 中 DashScope 默认一致，供 models 侧解析默认值引用
LLM_DEFAULT_API_URL = (
    'https://dashscope.aliyuncs.com/api/v1/services/aigc/text-generation/generation'
)

class AppSettingsModel:
    """键值配置，用于大模型等运行时参数（可由前端写入）。"""

    @staticmethod
    def get(key: str) -> str | None:
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT value FROM app_settings WHERE key = ?', (key,))
            row = cursor.fetchone()
            return row[0] if row and row[0] is not None else None

    @staticmethod
    def set(key: str, value: str):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO app_settings (key, value) VALUES (?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                (key, value),
            )
            conn.commit()

    @staticmethod
    def delete(key: str):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM app_settings WHERE key = ?', (key,))
            conn.commit()

    @staticmethod
    def get_llm_config_runtime():
        """
        合并数据库与环境变量：库内非空优先，否则回退 QWEN_* 环境变量，再回退内置默认。
        """
        db_key = (AppSettingsModel.get('llm_api_key') or '').strip()
        db_url = (AppSettingsModel.get('llm_api_url') or '').strip()
        db_model = (AppSettingsModel.get('llm_model') or '').strip()
        db_max = (AppSettingsModel.get('llm_max_tokens') or '').strip()
        db_temp = (AppSettingsModel.get('llm_temperature') or '').strip()

        api_key = db_key or (os.getenv('QWEN_API_KEY') or '').strip()
        api_url = db_url or (os.getenv('QWEN_API_URL') or '').strip() or LLM_DEFAULT_API_URL
        model = db_model or (os.getenv('QWEN_MODEL') or '').strip() or 'qwen-turbo'

        try:
            max_tokens = int(db_max) if db_max else int(os.getenv('QWEN_MAX_TOKENS', '500'))
        except ValueError:
            max_tokens = 500
        max_tokens = max(64, min(max_tokens, 8192))

        try:
            temperature = float(db_temp) if db_temp else float(os.getenv('QWEN_TEMPERATURE', '0.7'))
        except ValueError:
            temperature = 0.7
        temperature = max(0.0, min(temperature, 2.0))

        return {
            'api_key': api_key,
            'api_url': api_url,
            'model': model,
            'max_tokens': max_tokens,
            'temperature': temperature,
        }

    @staticmethod
    def has_stored_api_key() -> bool:
        v = AppSettingsModel.get('llm_api_key')
        return bool(v and str(v).strip())

class NewsModel:
    @staticmethod
    def create(title, url, content, published_date=None, category='未分类', read_time=0):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO news (title, url, content, published_date, status, category, read_time)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (title, url, content, published_date, 'processing', category, read_time))
            conn.commit()
            return cursor.lastrowid

    @staticmethod
    def get_all():
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id, title, url, summary, published_date, status, created_at, favorite, tags, category, read_time, quality_score
                FROM news
                ORDER BY favorite DESC, CASE
                    WHEN published_date IS NOT NULL AND published_date != '' THEN published_date
                    ELSE created_at
                END DESC
            ''')
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def get_by_id(news_id):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM news WHERE id = ?', (news_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def update_summary(news_id, summary, quality_score=0):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE news
                SET summary = ?, status = 'completed', quality_score = ?
                WHERE id = ?
            ''', (summary, quality_score, news_id))
            conn.commit()

    @staticmethod
    def update_status(news_id, status):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('UPDATE news SET status = ? WHERE id = ?', (status, news_id))
            conn.commit()

    @staticmethod
    def update_category(news_id, category):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('UPDATE news SET category = ? WHERE id = ?', (category, news_id))
            conn.commit()

    @staticmethod
    def delete(news_id):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM news WHERE id = ?', (news_id,))
            conn.commit()

    @staticmethod
    def exists_by_url(url):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT id FROM news WHERE url = ?', (url,))
            return cursor.fetchone() is not None

    @staticmethod
    def toggle_favorite(news_id):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT favorite FROM news WHERE id = ?', (news_id,))
            row = cursor.fetchone()
            if row:
                new_status = 0 if row[0] else 1
                cursor.execute('UPDATE news SET favorite = ? WHERE id = ?', (new_status, news_id))
                conn.commit()
                return new_status
            return None

    @staticmethod
    def update_tags(news_id, tags):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('UPDATE news SET tags = ? WHERE id = ?', (tags, news_id))
            conn.commit()

    @staticmethod
    def delete_batch(ids):
        with get_db() as conn:
            cursor = conn.cursor()
            placeholders = ','.join('?' * len(ids))
            cursor.execute(f'DELETE FROM news WHERE id IN ({placeholders})', ids)
            conn.commit()
            return cursor.rowcount

    @staticmethod
    def get_stats():
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM news')
            total = cursor.fetchone()[0]
            
            cursor.execute('SELECT COUNT(*) FROM news WHERE status = ?', ('completed',))
            completed = cursor.fetchone()[0]
            
            cursor.execute('SELECT COUNT(*) FROM news WHERE favorite = 1')
            favorites = cursor.fetchone()[0]
            
            cursor.execute('SELECT COUNT(*) FROM news WHERE date(created_at) = date("now")')
            today = cursor.fetchone()[0]
            
            cursor.execute('SELECT category, COUNT(*) as cnt FROM news GROUP BY category ORDER BY cnt DESC LIMIT 5')
            categories = [{'name': row[0], 'count': row[1]} for row in cursor.fetchall()]
            
            cursor.execute('''
                SELECT date(created_at) as day, COUNT(*) as cnt 
                FROM news 
                WHERE created_at >= date("now", "-7 days")
                GROUP BY day 
                ORDER BY day
            ''')
            daily = [{'date': row[0], 'count': row[1]} for row in cursor.fetchall()]
            
            return {
                'total': total,
                'completed': completed,
                'favorites': favorites,
                'today': today,
                'categories': categories,
                'daily': daily
            }

    @staticmethod
    def get_by_category(category):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id, title, url, summary, published_date, status, created_at, favorite, tags, category, read_time, quality_score
                FROM news
                WHERE category = ?
                ORDER BY favorite DESC, CASE
                    WHEN published_date IS NOT NULL AND published_date != '' THEN published_date
                    ELSE created_at
                END DESC
            ''', (category,))
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def get_favorites():
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id, title, url, summary, published_date, status, created_at, favorite, tags, category, read_time, quality_score
                FROM news
                WHERE favorite = 1
                ORDER BY CASE
                    WHEN published_date IS NOT NULL AND published_date != '' THEN published_date
                    ELSE created_at
                END DESC
            ''')
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def get_by_date_range(start_date=None, end_date=None):
        with get_db() as conn:
            cursor = conn.cursor()
            query = '''
                SELECT id, title, url, summary, published_date, status, created_at, favorite, tags, category, read_time, quality_score
                FROM news
                WHERE 1=1
            '''
            params = []

            if start_date:
                query += ' AND (published_date >= ? OR (published_date IS NULL AND created_at >= ?))'
                params.extend([start_date, start_date])

            if end_date:
                query += ' AND (published_date <= ? OR (published_date IS NULL AND created_at <= ?))'
                params.extend([end_date + ' 23:59:59', end_date + ' 23:59:59'])

            query += '''
                ORDER BY favorite DESC, CASE
                    WHEN published_date IS NOT NULL AND published_date != '' THEN published_date
                    ELSE created_at
                END DESC
            '''

            cursor.execute(query, params)
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def get_categories():
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT DISTINCT category FROM news ORDER BY category')
            rows = cursor.fetchall()
            return [row[0] for row in rows]

    @staticmethod
    def update_read_time(news_id, read_time):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('UPDATE news SET read_time = ? WHERE id = ?', (read_time, news_id))
            conn.commit()

class NewsSourceModel:
    @staticmethod
    def get_all():
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM news_sources ORDER BY created_at DESC')
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def create(name, url, source_type='rss'):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO news_sources (name, url, source_type)
                VALUES (?, ?, ?)
            ''', (name, url, source_type))
            conn.commit()
            return cursor.lastrowid

    @staticmethod
    def delete(source_id):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM news_sources WHERE id = ?', (source_id,))
            conn.commit()

    @staticmethod
    def update_last_fetched(source_id):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE news_sources SET last_fetched = CURRENT_TIMESTAMP WHERE id = ?
            ''', (source_id,))
            conn.commit()

    @staticmethod
    def toggle_enabled(source_id):
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT enabled FROM news_sources WHERE id = ?', (source_id,))
            row = cursor.fetchone()
            if row:
                new_status = 0 if row[0] else 1
                cursor.execute('UPDATE news_sources SET enabled = ? WHERE id = ?', (new_status, source_id))
                conn.commit()
                return new_status
            return None
