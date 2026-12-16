import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DB_PATH = DATA / "app.db"


@contextmanager
def connect():
    DATA.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    names = {row[1] for row in rows}
    if column not in names:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS works (
                id INTEGER PRIMARY KEY,
                content_type TEXT NOT NULL,
                theme TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                topics TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS platform_versions (
                id INTEGER PRIMARY KEY,
                work_id INTEGER NOT NULL REFERENCES works(id),
                platform TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                topics TEXT NOT NULL DEFAULT '[]',
                asset_order TEXT NOT NULL DEFAULT '[]',
                cover_asset_id INTEGER,
                status TEXT NOT NULL DEFAULT 'draft',
                note_url TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                UNIQUE(work_id, platform)
            );
            CREATE TABLE IF NOT EXISTS assets (
                id INTEGER PRIMARY KEY,
                work_id INTEGER NOT NULL REFERENCES works(id),
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                sort_order INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS suggestions (
                id INTEGER PRIMARY KEY,
                version_id INTEGER NOT NULL REFERENCES platform_versions(id),
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                topics TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        ensure_column(
            conn,
            "platform_versions",
            "asset_order",
            "asset_order TEXT NOT NULL DEFAULT '[]'",
        )
        ensure_column(
            conn,
            "platform_versions",
            "cover_asset_id",
            "cover_asset_id INTEGER",
        )
        for column in (
            "view_count",
            "like_count",
            "collect_count",
            "comment_count",
            "share_count",
        ):
            ensure_column(conn, "platform_versions", column, f"{column} INTEGER")
        ensure_column(conn, "platform_versions", "stats_at", "stats_at TEXT")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def parse_topics(text: str) -> str:
    items: list[str] = []
    for line in text.splitlines():
        item = line.strip().lstrip("#").strip()
        if item and item not in items:
            items.append(item)
    return json.dumps(items, ensure_ascii=False)


def topics_text(raw: str) -> str:
    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        return ""
    if not isinstance(items, list):
        return ""
    return "\n".join(str(item) for item in items)


def create_work(content_type: str, platform_ids: list[str]) -> int:
    stamp = now()
    with connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO works (content_type, created_at, updated_at)
            VALUES (?, ?, ?)
            """,
            (content_type, stamp, stamp),
        )
        work_id = cursor.lastrowid
        for platform_id in platform_ids:
            conn.execute(
                """
                INSERT INTO platform_versions (work_id, platform, status, updated_at)
                VALUES (?, ?, 'draft', ?)
                """,
                (work_id, platform_id, stamp),
            )
    return int(work_id)


def list_works() -> list[dict]:
    with connect() as conn:
        works = conn.execute(
            """
            SELECT id, content_type, theme, title, updated_at
            FROM works
            ORDER BY updated_at DESC, id DESC
            """
        ).fetchall()
        versions = conn.execute(
            """
            SELECT work_id, platform, title, note_url, status, view_count,
                   like_count, collect_count, comment_count, share_count, stats_at
            FROM platform_versions
            ORDER BY id
            """
        ).fetchall()
        grouped: dict[int, list[dict]] = {}
        for version in versions:
            grouped.setdefault(version["work_id"], []).append(
                {
                    "platform": version["platform"],
                    "title": version["title"],
                    "note_url": version["note_url"],
                    "status": version["status"],
                    "view_count": version["view_count"],
                    "like_count": version["like_count"],
                    "collect_count": version["collect_count"],
                    "comment_count": version["comment_count"],
                    "share_count": version["share_count"],
                    "stats_at": version["stats_at"],
                }
            )
        return [
            {
                "id": work["id"],
                "content_type": work["content_type"],
                "theme": work["theme"],
                "title": work["title"],
                "updated_at": work["updated_at"],
                "versions": grouped.get(work["id"], []),
            }
            for work in works
        ]


def save_version_stats(
    work_id: int,
    platform_id: str,
    view_count: int,
    like_count: int,
    collect_count: int,
    comment_count: int,
    share_count: int,
) -> bool:
    with connect() as conn:
        cursor = conn.execute(
            """
            UPDATE platform_versions
            SET view_count = ?, like_count = ?, collect_count = ?,
                comment_count = ?, share_count = ?, stats_at = ?
            WHERE work_id = ? AND platform = ?
            """,
            (
                view_count,
                like_count,
                collect_count,
                comment_count,
                share_count,
                now(),
                work_id,
                platform_id,
            ),
        )
        return cursor.rowcount > 0


def get_work(work_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM works WHERE id = ?", (work_id,)).fetchone()
        return dict(row) if row else None


def get_version(work_id: int, platform_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT * FROM platform_versions
            WHERE work_id = ? AND platform = ?
            """,
            (work_id, platform_id),
        ).fetchone()
        return dict(row) if row else None


def update_image_work(
    work_id: int,
    platform_id: str,
    theme: str,
    title: str,
    body: str,
    topics: str,
    version_title: str,
    version_body: str,
    version_topics: str,
) -> bool:
    stamp = now()
    with connect() as conn:
        work = conn.execute(
            "SELECT content_type FROM works WHERE id = ?",
            (work_id,),
        ).fetchone()
        if work is None or work["content_type"] != "image":
            return False
        conn.execute(
            """
            UPDATE works
            SET theme = ?, title = ?, body = ?, topics = ?, updated_at = ?
            WHERE id = ?
            """,
            (theme, title, body, topics, stamp, work_id),
        )
        conn.execute(
            """
            UPDATE platform_versions
            SET title = ?, body = ?, topics = ?, updated_at = ?
            WHERE work_id = ? AND platform = ?
            """,
            (version_title, version_body, version_topics, stamp, work_id, platform_id),
        )
    return True


def update_video_work(work_id: int, theme: str, title: str) -> bool:
    stamp = now()
    with connect() as conn:
        work = conn.execute(
            "SELECT content_type FROM works WHERE id = ?",
            (work_id,),
        ).fetchone()
        if work is None or work["content_type"] != "video":
            return False
        conn.execute(
            """
            UPDATE works
            SET theme = ?, title = ?, updated_at = ?
            WHERE id = ?
            """,
            (theme, title, stamp, work_id),
        )
        conn.execute(
            """
            UPDATE platform_versions
            SET updated_at = ?
            WHERE work_id = ?
            """,
            (stamp, work_id),
        )
    return True


def update_source_fields(work_id: int, theme: str, title: str, body: str, topics: str) -> bool:
    stamp = now()
    with connect() as conn:
        work = conn.execute(
            "SELECT content_type FROM works WHERE id = ?",
            (work_id,),
        ).fetchone()
        if work is None or work["content_type"] != "image":
            return False
        conn.execute(
            """
            UPDATE works
            SET theme = ?, title = ?, body = ?, topics = ?, updated_at = ?
            WHERE id = ?
            """,
            (theme, title, body, topics, stamp, work_id),
        )
    return True


def write_version_fields(
    work_id: int,
    platform_id: str,
    title: str,
    body: str,
    topics: str,
) -> None:
    stamp = now()
    with connect() as conn:
        conn.execute(
            """
            UPDATE platform_versions
            SET title = ?, body = ?, topics = ?, updated_at = ?
            WHERE work_id = ? AND platform = ?
            """,
            (title, body, topics, stamp, work_id, platform_id),
        )
        conn.execute(
            "UPDATE works SET updated_at = ? WHERE id = ?",
            (stamp, work_id),
        )


def save_publish_mark(work_id: int, platform_id: str, note_url: str, status: str) -> None:
    stamp = now()
    with connect() as conn:
        conn.execute(
            """
            UPDATE platform_versions
            SET note_url = ?, status = ?, updated_at = ?
            WHERE work_id = ? AND platform = ?
            """,
            (note_url, status, stamp, work_id, platform_id),
        )
        conn.execute(
            "UPDATE works SET updated_at = ? WHERE id = ?",
            (stamp, work_id),
        )


def set_version_status(work_id: int, platform_id: str, status: str) -> None:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT status FROM platform_versions
            WHERE work_id = ? AND platform = ?
            """,
            (work_id, platform_id),
        ).fetchone()
        if row is None or row["status"] in {status, "published"}:
            return
        conn.execute(
            """
            UPDATE platform_versions
            SET status = ?
            WHERE work_id = ? AND platform = ?
            """,
            (status, work_id, platform_id),
        )


def list_assets(work_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM assets
            WHERE work_id = ?
            ORDER BY sort_order, id
            """,
            (work_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_asset(work_id: int, asset_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM assets WHERE id = ? AND work_id = ?",
            (asset_id, work_id),
        ).fetchone()
        return dict(row) if row else None


def _order_ids(raw: str, known: set[int]) -> list[int]:
    try:
        parsed = json.loads(raw or "[]")
    except json.JSONDecodeError:
        parsed = []
    order: list[int] = []
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, int) and item in known and item not in order:
                order.append(item)
    return order


def sync_version_assets(work_id: int, platform_id: str) -> list[dict]:
    with connect() as conn:
        version = conn.execute(
            """
            SELECT asset_order, cover_asset_id FROM platform_versions
            WHERE work_id = ? AND platform = ?
            """,
            (work_id, platform_id),
        ).fetchone()
        rows = conn.execute(
            """
            SELECT * FROM assets
            WHERE work_id = ?
            ORDER BY sort_order, id
            """,
            (work_id,),
        ).fetchall()
        assets = [dict(row) for row in rows]
        known = {asset["id"]: asset for asset in assets}
        order = _order_ids(version["asset_order"] if version else "[]", set(known))
        for asset in assets:
            if asset["id"] not in order:
                order.append(asset["id"])
        cover = order[0] if order else None
        stored_cover = version["cover_asset_id"] if version else None
        if version is not None and (
            _order_ids(version["asset_order"], set(known)) != order or stored_cover != cover
        ):
            conn.execute(
                """
                UPDATE platform_versions
                SET asset_order = ?, cover_asset_id = ?
                WHERE work_id = ? AND platform = ?
                """,
                (json.dumps(order), cover, work_id, platform_id),
            )
        return [known[asset_id] for asset_id in order]


def add_assets(work_id: int, platform_id: str, items: list[dict]) -> None:
    stamp = now()
    with connect() as conn:
        current = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS last FROM assets WHERE work_id = ?",
            (work_id,),
        ).fetchone()
        sort_order = int(current["last"])
        version = conn.execute(
            """
            SELECT asset_order FROM platform_versions
            WHERE work_id = ? AND platform = ?
            """,
            (work_id, platform_id),
        ).fetchone()
        known_rows = conn.execute(
            "SELECT id FROM assets WHERE work_id = ?",
            (work_id,),
        ).fetchall()
        known = {row["id"] for row in known_rows}
        order = _order_ids(version["asset_order"] if version else "[]", known)
        for item in items:
            sort_order += 1
            cursor = conn.execute(
                """
                INSERT INTO assets (
                    work_id, original_name, stored_name, width, height, sort_order, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    item["original_name"],
                    item["stored_name"],
                    item["width"],
                    item["height"],
                    sort_order,
                    stamp,
                ),
            )
            order.append(int(cursor.lastrowid))
        cover = order[0] if order else None
        conn.execute(
            """
            UPDATE platform_versions
            SET asset_order = ?, cover_asset_id = ?, updated_at = ?
            WHERE work_id = ? AND platform = ?
            """,
            (json.dumps(order), cover, stamp, work_id, platform_id),
        )
        conn.execute(
            "UPDATE works SET updated_at = ? WHERE id = ?",
            (stamp, work_id),
        )


def delete_asset(work_id: int, asset_id: int, platform_id: str) -> str | None:
    stamp = now()
    with connect() as conn:
        row = conn.execute(
            "SELECT stored_name FROM assets WHERE id = ? AND work_id = ?",
            (asset_id, work_id),
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
        remaining = conn.execute(
            """
            SELECT id FROM assets
            WHERE work_id = ?
            ORDER BY sort_order, id
            """,
            (work_id,),
        ).fetchall()
        ids = [item["id"] for item in remaining]
        for index, item_id in enumerate(ids):
            conn.execute(
                "UPDATE assets SET sort_order = ? WHERE id = ?",
                (index, item_id),
            )
        version = conn.execute(
            """
            SELECT asset_order FROM platform_versions
            WHERE work_id = ? AND platform = ?
            """,
            (work_id, platform_id),
        ).fetchone()
        order = [
            item_id
            for item_id in _order_ids(version["asset_order"] if version else "[]", set(ids))
            if item_id != asset_id
        ]
        for item_id in ids:
            if item_id not in order:
                order.append(item_id)
        cover = order[0] if order else None
        conn.execute(
            """
            UPDATE platform_versions
            SET asset_order = ?, cover_asset_id = ?, updated_at = ?
            WHERE work_id = ? AND platform = ?
            """,
            (json.dumps(order), cover, stamp, work_id, platform_id),
        )
        conn.execute(
            "UPDATE works SET updated_at = ? WHERE id = ?",
            (stamp, work_id),
        )
        return row["stored_name"]


def _swap(ids: list[int], asset_id: int, direction: str) -> list[int] | None:
    if asset_id not in ids:
        return None
    index = ids.index(asset_id)
    target = index - 1 if direction == "up" else index + 1
    if target < 0 or target >= len(ids):
        return ids
    ids[index], ids[target] = ids[target], ids[index]
    return ids


def move_source_asset(work_id: int, asset_id: int, direction: str) -> bool:
    stamp = now()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id FROM assets
            WHERE work_id = ?
            ORDER BY sort_order, id
            """,
            (work_id,),
        ).fetchall()
        ids = [row["id"] for row in rows]
        moved = _swap(ids, asset_id, direction)
        if moved is None:
            return False
        for index, item_id in enumerate(moved):
            conn.execute(
                "UPDATE assets SET sort_order = ? WHERE id = ?",
                (index, item_id),
            )
        conn.execute(
            "UPDATE works SET updated_at = ? WHERE id = ?",
            (stamp, work_id),
        )
    return True


def move_version_asset(work_id: int, platform_id: str, asset_id: int, direction: str) -> bool:
    stamp = now()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id FROM assets
            WHERE work_id = ?
            ORDER BY sort_order, id
            """,
            (work_id,),
        ).fetchall()
        ids = [row["id"] for row in rows]
        if asset_id not in ids:
            return False
        version = conn.execute(
            """
            SELECT asset_order FROM platform_versions
            WHERE work_id = ? AND platform = ?
            """,
            (work_id, platform_id),
        ).fetchone()
        order = _order_ids(version["asset_order"] if version else "[]", set(ids))
        for item_id in ids:
            if item_id not in order:
                order.append(item_id)
        moved = _swap(order, asset_id, direction)
        if moved is None:
            return False
        cover = moved[0] if moved else None
        conn.execute(
            """
            UPDATE platform_versions
            SET asset_order = ?, cover_asset_id = ?, updated_at = ?
            WHERE work_id = ? AND platform = ?
            """,
            (json.dumps(moved), cover, stamp, work_id, platform_id),
        )
        conn.execute(
            "UPDATE works SET updated_at = ? WHERE id = ?",
            (stamp, work_id),
        )
    return True


def pending_suggestion(version_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT * FROM suggestions
            WHERE version_id = ? AND status = 'pending'
            ORDER BY id DESC
            LIMIT 1
            """,
            (version_id,),
        ).fetchone()
        return dict(row) if row else None


def replace_pending(version_id: int, title: str, body: str, topics: str) -> int:
    stamp = now()
    with connect() as conn:
        conn.execute(
            """
            UPDATE suggestions
            SET status = 'discarded'
            WHERE version_id = ? AND status = 'pending'
            """,
            (version_id,),
        )
        cursor = conn.execute(
            """
            INSERT INTO suggestions (version_id, title, body, topics, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
            """,
            (version_id, title, body, topics, stamp),
        )
        return int(cursor.lastrowid)


def take_pending_suggestion(suggestion_id: int, version_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT * FROM suggestions
            WHERE id = ? AND version_id = ? AND status = 'pending'
            """,
            (suggestion_id, version_id),
        ).fetchone()
        return dict(row) if row else None


def mark_suggestion(suggestion_id: int, status: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE suggestions SET status = ? WHERE id = ?",
            (status, suggestion_id),
        )
