"""SQLite storage with schema migrations, deduplication, pinning, and pruning."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from clipstack.config import get_db_path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class ClipboardItem:
    """Represents a stored clipboard history entry."""

    id: int
    kind: str  # "text" | "image" | "files"
    content_hash: str
    text_content: str | None
    blob_content: bytes | None
    mime_type: str
    preview_text: str
    file_paths: list[str]
    image_width: int | None
    image_height: int | None
    byte_size: int
    source_app: str | None
    pinned: bool
    created_at: float
    updated_at: float


def compute_content_hash(kind: str, mime_type: str, payload: bytes) -> str:
    """Compute a deterministic SHA-256 content hash for deduplication."""
    hasher = hashlib.sha256()
    hasher.update(f"{kind}:{mime_type}:".encode())
    hasher.update(payload)
    return hasher.hexdigest()


def _format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class ClipboardStore:
    """Thread-safe/process-safe SQLite clipboard history store.

    Note: History is stored unencrypted locally with 0600 file permissions.
    """

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.db_path.parent, 0o700)
        self._conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        if self.db_path.exists():
            os.chmod(self.db_path, 0o600)
        self._configure_and_migrate()
        if self.db_path.exists():
            os.chmod(self.db_path, 0o600)

    def _configure_and_migrate(self) -> None:
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version < 1:
                self._migrate_v1()
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                logger.info("Initialized clipboard database schema v%d", SCHEMA_VERSION)

    def _migrate_v1(self) -> None:
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS clipboard_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK (kind IN ('text', 'image', 'files')),
                content_hash TEXT NOT NULL UNIQUE,
                text_content TEXT,
                blob_content BLOB,
                mime_type TEXT NOT NULL,
                preview_text TEXT NOT NULL,
                meta_json TEXT NOT NULL DEFAULT '{}',
                byte_size INTEGER NOT NULL,
                source_app TEXT,
                pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_items_order
            ON clipboard_items (pinned DESC, updated_at DESC, id DESC)
            """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_items_unpinned_age
            ON clipboard_items (pinned, updated_at ASC, id ASC)
            """)

    def close(self) -> None:
        """Close the SQLite connection."""
        self._conn.close()

    def schema_version(self) -> int:
        """Return the current SQLite schema version."""
        return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    def _row_to_item(self, row: sqlite3.Row) -> ClipboardItem:
        meta = json.loads(row["meta_json"] or "{}")
        return ClipboardItem(
            id=int(row["id"]),
            kind=str(row["kind"]),
            content_hash=str(row["content_hash"]),
            text_content=row["text_content"],
            blob_content=bytes(row["blob_content"]) if row["blob_content"] is not None else None,
            mime_type=str(row["mime_type"]),
            preview_text=str(row["preview_text"]),
            file_paths=list(meta.get("file_paths", [])),
            image_width=meta.get("width"),
            image_height=meta.get("height"),
            byte_size=int(row["byte_size"]),
            source_app=row["source_app"],
            pinned=bool(row["pinned"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    def _upsert_item(
        self,
        *,
        kind: str,
        content_hash: str,
        text_content: str | None,
        blob_content: bytes | None,
        mime_type: str,
        preview_text: str,
        meta: dict[str, object],
        byte_size: int,
        source_app: str | None,
        max_history: int,
        max_item_bytes: int,
        timestamp: float | None = None,
    ) -> ClipboardItem | None:
        if byte_size <= 0 or byte_size > max_item_bytes:
            logger.info(
                "Skipping clipboard %s item (%d bytes exceeds limit %d)",
                kind,
                byte_size,
                max_item_bytes,
            )
            return None

        now = timestamp if timestamp is not None else time.time()
        meta_json = json.dumps(meta)

        with self._conn:
            existing = self._conn.execute(
                "SELECT id, pinned FROM clipboard_items WHERE content_hash = ?",
                (content_hash,),
            ).fetchone()

            if existing is not None:
                item_id = int(existing["id"])
                self._conn.execute(
                    """
                    UPDATE clipboard_items
                    SET updated_at = ?,
                        source_app = COALESCE(?, source_app),
                        preview_text = ?,
                        meta_json = ?
                    WHERE id = ?
                    """,
                    (now, source_app, preview_text, meta_json, item_id),
                )
            else:
                cur = self._conn.execute(
                    """
                    INSERT INTO clipboard_items (
                        kind, content_hash, text_content, blob_content,
                        mime_type, preview_text, meta_json, byte_size,
                        source_app, pinned, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        kind,
                        content_hash,
                        text_content,
                        blob_content,
                        mime_type,
                        preview_text,
                        meta_json,
                        byte_size,
                        source_app,
                        now,
                        now,
                    ),
                )
                item_id = int(cur.lastrowid)
                self._prune_unpinned(max_history)

            row = self._conn.execute(
                "SELECT * FROM clipboard_items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_item(row) if row else None

    def _prune_unpinned(self, max_history: int) -> int:
        if max_history < 1:
            return 0
        count_row = self._conn.execute(
            "SELECT COUNT(*) FROM clipboard_items WHERE pinned = 0"
        ).fetchone()
        unpinned_count = int(count_row[0])
        excess = unpinned_count - max_history
        if excess <= 0:
            return 0
        cur = self._conn.execute(
            """
            DELETE FROM clipboard_items
            WHERE id IN (
                SELECT id FROM clipboard_items
                WHERE pinned = 0
                ORDER BY updated_at ASC, id ASC
                LIMIT ?
            )
            """,
            (excess,),
        )
        return cur.rowcount

    def prune_to_limit(self, max_history: int) -> int:
        """Enforce max_history on unpinned items immediately."""
        with self._conn:
            return self._prune_unpinned(max_history)

    def add_text(
        self,
        text: str,
        *,
        mime_type: str = "text/plain;charset=utf-8",
        source_app: str | None = None,
        max_history: int = 50,
        max_item_bytes: int = 5 * 1024 * 1024,
        timestamp: float | None = None,
    ) -> ClipboardItem | None:
        """Store or bump a text clipboard entry. Ignores empty/whitespace-only? Keep whitespace if non-empty."""
        if not text:
            return None
        payload = text.encode("utf-8", errors="replace")
        content_hash = compute_content_hash("text", "text/plain", payload)
        preview = " ".join(text.strip().splitlines())[:240] or "(whitespace)"
        return self._upsert_item(
            kind="text",
            content_hash=content_hash,
            text_content=text,
            blob_content=None,
            mime_type=mime_type,
            preview_text=preview,
            meta={},
            byte_size=len(payload),
            source_app=source_app,
            max_history=max_history,
            max_item_bytes=max_item_bytes,
            timestamp=timestamp,
        )

    def add_image(
        self,
        png_bytes: bytes,
        *,
        width: int | None = None,
        height: int | None = None,
        mime_type: str = "image/png",
        source_app: str | None = None,
        max_history: int = 50,
        max_item_bytes: int = 5 * 1024 * 1024,
        timestamp: float | None = None,
    ) -> ClipboardItem | None:
        """Store or bump an image clipboard entry (PNG bytes)."""
        if not png_bytes:
            return None
        content_hash = compute_content_hash("image", "image/png", png_bytes)
        dims = f"{width}x{height}, " if width and height else ""
        preview = f"Image ({dims}{_format_bytes(len(png_bytes))})"
        return self._upsert_item(
            kind="image",
            content_hash=content_hash,
            text_content=None,
            blob_content=png_bytes,
            mime_type=mime_type,
            preview_text=preview,
            meta={"width": width, "height": height},
            byte_size=len(png_bytes),
            source_app=source_app,
            max_history=max_history,
            max_item_bytes=max_item_bytes,
            timestamp=timestamp,
        )

    def add_files(
        self,
        file_paths: list[str],
        *,
        mime_type: str = "text/uri-list",
        source_app: str | None = None,
        max_history: int = 50,
        max_item_bytes: int = 5 * 1024 * 1024,
        timestamp: float | None = None,
    ) -> ClipboardItem | None:
        """Store or bump a file-path list clipboard entry."""
        cleaned = [p.strip() for p in file_paths if p and p.strip()]
        if not cleaned:
            return None
        joined = "\n".join(cleaned)
        payload = joined.encode("utf-8")
        content_hash = compute_content_hash("files", "text/uri-list", payload)
        names = [Path(p).name or p for p in cleaned[:3]]
        suffix = f" (+{len(cleaned) - 3} more)" if len(cleaned) > 3 else ""
        preview = (
            f"{len(cleaned)} file{'s' if len(cleaned) != 1 else ''}: {', '.join(names)}{suffix}"
        )
        return self._upsert_item(
            kind="files",
            content_hash=content_hash,
            text_content=joined,
            blob_content=None,
            mime_type=mime_type,
            preview_text=preview,
            meta={"file_paths": cleaned},
            byte_size=len(payload),
            source_app=source_app,
            max_history=max_history,
            max_item_bytes=max_item_bytes,
            timestamp=timestamp,
        )

    def list_items(self, query: str = "", limit: int | None = None) -> list[ClipboardItem]:
        """List stored clipboard items, pinned first then most recently updated."""
        sql = "SELECT * FROM clipboard_items"
        params: list[object] = []
        q = query.strip()
        if q:
            like = f"%{q}%"
            sql += " WHERE (preview_text LIKE ? OR COALESCE(text_content, '') LIKE ?)"
            params.extend([like, like])
        sql += " ORDER BY pinned DESC, updated_at DESC, id DESC"
        if limit is not None and limit > 0:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_item(r) for r in rows]

    def get_item(self, item_id: int) -> ClipboardItem | None:
        """Fetch a single item by ID."""
        row = self._conn.execute(
            "SELECT * FROM clipboard_items WHERE id = ?", (item_id,)
        ).fetchone()
        return self._row_to_item(row) if row else None

    def set_pinned(self, item_id: int, pinned: bool) -> bool:
        """Set pin state for an item. Returns True if item exists."""
        with self._conn:
            cur = self._conn.execute(
                "UPDATE clipboard_items SET pinned = ? WHERE id = ?",
                (1 if pinned else 0, item_id),
            )
            return cur.rowcount > 0

    def toggle_pinned(self, item_id: int) -> bool | None:
        """Toggle pin state. Returns new pin state or None if item not found."""
        with self._conn:
            row = self._conn.execute(
                "SELECT pinned FROM clipboard_items WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                return None
            new_state = not bool(row["pinned"])
            self._conn.execute(
                "UPDATE clipboard_items SET pinned = ? WHERE id = ?",
                (1 if new_state else 0, item_id),
            )
            return new_state

    def delete_item(self, item_id: int) -> bool:
        """Delete a single item by ID."""
        with self._conn:
            cur = self._conn.execute("DELETE FROM clipboard_items WHERE id = ?", (item_id,))
            return cur.rowcount > 0

    def clear_unpinned(self) -> int:
        """Delete all unpinned items while keeping pinned items intact."""
        with self._conn:
            cur = self._conn.execute("DELETE FROM clipboard_items WHERE pinned = 0")
            return cur.rowcount

    def clear_all(self, include_pinned: bool = False) -> int:
        """Clear clipboard history (pinned items survive unless include_pinned=True)."""
        if not include_pinned:
            return self.clear_unpinned()
        with self._conn:
            cur = self._conn.execute("DELETE FROM clipboard_items")
            return cur.rowcount

    def stats(self) -> dict[str, int]:
        """Return item counts (total, pinned, unpinned)."""
        row = self._conn.execute("""
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN pinned = 1 THEN 1 ELSE 0 END), 0) AS pinned
            FROM clipboard_items
            """).fetchone()
        total = int(row["total"])
        pinned = int(row["pinned"])
        return {"total": total, "pinned": pinned, "unpinned": total - pinned}
