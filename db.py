import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


class Database:
    def __init__(self, db_path: str = "bot_tasks.db") -> None:
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def today_str() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    url TEXT NOT NULL,
                    novel_title TEXT DEFAULT 'WTR-Lab Novel',
                    status TEXT NOT NULL DEFAULT 'queued', -- queued | running | completed | failed | cancelled
                    total_chapters INTEGER DEFAULT 0,
                    fetched_chapters INTEGER DEFAULT 0,
                    last_chapter_index INTEGER DEFAULT 0,
                    epub_path TEXT,
                    error_msg TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chapters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    chapter_index INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    content_html TEXT NOT NULL,
                    UNIQUE(url, chapter_index)
                );

                CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id INTEGER NOT NULL,
                    usage_date TEXT NOT NULL,
                    chapters_fetched INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, usage_date)
                );
                """
            )

    def create_task(self, user_id: int, url: str, novel_title: str = "WTR-Lab Novel") -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks (user_id, url, novel_title, status, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', ?, ?)
                """,
                (user_id, url, novel_title, now, now),
            )
            return int(cur.lastrowid)

    def get_queue(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, url, novel_title, status, fetched_chapters, total_chapters
                FROM tasks
                WHERE status IN ('queued', 'running')
                ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END, id ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_tasks(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, novel_title, status, fetched_chapters, total_chapters, updated_at
                FROM tasks
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_user_tasks(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, url, novel_title, status, fetched_chapters, total_chapters, epub_path, error_msg
                FROM tasks
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def pop_next_queued_task(self) -> Optional[Dict[str, Any]]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE status = 'queued' ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE tasks SET status = 'running', updated_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (row["id"],)).fetchone()
            return dict(updated) if updated else None

    def update_task_progress(
        self,
        task_id: int,
        fetched_chapters: int,
        total_chapters: int,
        last_chapter_index: int,
        novel_title: Optional[str] = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            if novel_title:
                conn.execute(
                    """
                    UPDATE tasks
                    SET novel_title = ?, fetched_chapters = ?, total_chapters = ?,
                        last_chapter_index = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (novel_title, fetched_chapters, total_chapters, last_chapter_index, now, task_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE tasks
                    SET fetched_chapters = ?, total_chapters = ?,
                        last_chapter_index = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (fetched_chapters, total_chapters, last_chapter_index, now, task_id),
                )

    def finish_task(
        self,
        task_id: int,
        status: str,
        epub_path: Optional[str] = None,
        error_msg: Optional[str] = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, epub_path = ?, error_msg = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, epub_path, error_msg, now, task_id),
            )

    def is_task_cancelled(self, task_id: int) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return bool(row and row["status"] == "cancelled")

    def cancel_user_tasks(self, user_id: int) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE tasks
                SET status = 'cancelled', updated_at = ?
                WHERE user_id = ? AND status IN ('queued', 'running')
                """,
                (now, user_id),
            )
            return cur.rowcount

    def requeue_latest_failed(self, user_id: int) -> Optional[int]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id FROM tasks
                WHERE user_id = ? AND status IN ('failed', 'cancelled')
                ORDER BY id DESC LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE tasks SET status = 'queued', error_msg = NULL, updated_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            return int(row["id"])

    def get_cached_chapter(self, url: str, chapter_index: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT title, content_html FROM chapters WHERE url = ? AND chapter_index = ?",
                (url, chapter_index),
            ).fetchone()
            return dict(row) if row else None

    def save_chapter(self, url: str, chapter_index: int, title: str, content_html: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO chapters (url, chapter_index, title, content_html)
                VALUES (?, ?, ?, ?)
                """,
                (url, chapter_index, title, content_html),
            )

    def get_daily_used(self, user_id: int) -> int:
        today = self.today_str()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT chapters_fetched FROM daily_usage WHERE user_id = ? AND usage_date = ?",
                (user_id, today),
            ).fetchone()
            return int(row["chapters_fetched"]) if row else 0

    def add_daily_used(self, user_id: int, count: int) -> None:
        if count <= 0:
            return
        today = self.today_str()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_usage (user_id, usage_date, chapters_fetched)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, usage_date)
                DO UPDATE SET chapters_fetched = chapters_fetched + excluded.chapters_fetched
                """,
                (user_id, today, count),
            )
              
