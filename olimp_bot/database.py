import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional, Tuple

import aiosqlite


@dataclass
class Feedback:
    id: int
    user_id: int
    username: Optional[str]
    full_name: Optional[str]
    created_at: str
    rating: int
    meal_type: str
    liked: Optional[str]
    improve: Optional[str]


CREATE_FEEDBACKS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS feedbacks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    username TEXT,
    full_name TEXT,
    created_at TEXT NOT NULL,
    rating INTEGER NOT NULL,
    meal_type TEXT NOT NULL,
    liked TEXT,
    improve TEXT
);
"""

CREATE_PHOTOS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id INTEGER NOT NULL,
    file_id TEXT NOT NULL,
    FOREIGN KEY (feedback_id) REFERENCES feedbacks(id) ON DELETE CASCADE
);
"""

CREATE_INDEXES_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_feedbacks_created_at ON feedbacks(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_feedbacks_rating ON feedbacks(rating);",
    "CREATE INDEX IF NOT EXISTS idx_feedbacks_meal_type ON feedbacks(meal_type);",
    "CREATE INDEX IF NOT EXISTS idx_photos_feedback_id ON photos(feedback_id);",
]


async def init_db(db_path: str) -> None:
    import os
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute(CREATE_FEEDBACKS_TABLE_SQL)
        await db.execute(CREATE_PHOTOS_TABLE_SQL)
        for sql in CREATE_INDEXES_SQL:
            await db.execute(sql)
        await db.commit()


async def insert_feedback(
    db_path: str,
    user_id: int,
    username: Optional[str],
    full_name: Optional[str],
    rating: int,
    meal_type: str,
    liked: Optional[str],
    improve: Optional[str],
) -> int:
    created_at = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            """
            INSERT INTO feedbacks (user_id, username, full_name, created_at, rating, meal_type, liked, improve)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, username, full_name, created_at, rating, meal_type, liked, improve),
        )
        await db.commit()
        return cursor.lastrowid


async def insert_photo(db_path: str, feedback_id: int, file_id: str) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT INTO photos (feedback_id, file_id) VALUES (?, ?)",
            (feedback_id, file_id),
        )
        await db.commit()


async def get_summary_stats(db_path: str) -> Tuple[int, Optional[float], List[Tuple[str, int, Optional[float]]]]:
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("SELECT COUNT(*), AVG(rating) FROM feedbacks")
        row = await cursor.fetchone()
        count = int(row[0]) if row and row[0] is not None else 0
        avg = float(row[1]) if row and row[1] is not None else None

        per_meal: List[Tuple[str, int, Optional[float]]] = []
        cursor = await db.execute(
            "SELECT meal_type, COUNT(*), AVG(rating) FROM feedbacks GROUP BY meal_type ORDER BY meal_type"
        )
        for meal, c, a in await cursor.fetchall():
            per_meal.append((str(meal), int(c), float(a) if a is not None else None))
        return count, avg, per_meal


async def get_recent_low_ratings(db_path: str, limit: int = 5) -> List[Feedback]:
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT id, user_id, username, full_name, created_at, rating, meal_type, liked, improve
            FROM feedbacks
            WHERE rating <= 6
            ORDER BY datetime(created_at) DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
        result: List[Feedback] = []
        for r in rows:
            result.append(
                Feedback(
                    id=int(r[0]),
                    user_id=int(r[1]),
                    username=r[2],
                    full_name=r[3],
                    created_at=r[4],
                    rating=int(r[5]),
                    meal_type=r[6],
                    liked=r[7],
                    improve=r[8],
                )
            )
        return result


async def get_photos_for_feedback(db_path: str, feedback_id: int) -> List[str]:
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("SELECT file_id FROM photos WHERE feedback_id = ? ORDER BY id", (feedback_id,))
        rows = await cursor.fetchall()
        return [r[0] for r in rows]


async def export_csv_bytes(db_path: str) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "id",
        "created_at",
        "user_id",
        "username",
        "full_name",
        "rating",
        "meal_type",
        "liked",
        "improve",
        "photo_file_ids",
    ])
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            "SELECT id, created_at, user_id, username, full_name, rating, meal_type, liked, improve FROM feedbacks ORDER BY datetime(created_at) DESC"
        )
        rows = await cursor.fetchall()
        for r in rows:
            fid = int(r[0])
            cursor_p = await db.execute("SELECT file_id FROM photos WHERE feedback_id = ? ORDER BY id", (fid,))
            photo_rows = await cursor_p.fetchall()
            photo_ids = " ".join([p[0] for p in photo_rows]) if photo_rows else ""
            writer.writerow([
                fid,
                r[1],
                int(r[2]),
                r[3] or "",
                r[4] or "",
                int(r[5]),
                r[6],
                r[7] or "",
                r[8] or "",
                photo_ids,
            ])
    return output.getvalue().encode("utf-8")