"""Unit tests for SQLite clipboard storage, deduplication, pinning, and pruning."""

from __future__ import annotations

import stat
from pathlib import Path

from clipstack.storage import SCHEMA_VERSION, ClipboardStore


def test_schema_version_and_permissions(tmp_path: Path) -> None:
    db_file = tmp_path / "data" / "history.db"
    store = ClipboardStore(db_file)
    try:
        assert store.schema_version() == SCHEMA_VERSION
        assert stat.S_IMODE(db_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(db_file.parent.stat().st_mode) == 0o700
    finally:
        store.close()


def test_add_text_and_dedup_moves_to_top(tmp_path: Path) -> None:
    store = ClipboardStore(tmp_path / "history.db")
    try:
        a = store.add_text("alpha", timestamp=100.0)
        b = store.add_text("beta", timestamp=200.0)
        assert a is not None and b is not None

        items = store.list_items()
        assert [i.text_content for i in items] == ["beta", "alpha"]

        # Re-copying "alpha" updates timestamp and moves it to top without duplicate row
        a2 = store.add_text("alpha", timestamp=300.0)
        assert a2 is not None
        assert a2.id == a.id
        items = store.list_items()
        assert [i.text_content for i in items] == ["alpha", "beta"]
        assert store.stats()["total"] == 2
    finally:
        store.close()


def test_pinning_stays_on_top_and_survives_clear_and_limit(tmp_path: Path) -> None:
    store = ClipboardStore(tmp_path / "history.db")
    try:
        pinned_item = store.add_text("keep me", timestamp=10.0)
        assert pinned_item is not None
        assert store.set_pinned(pinned_item.id, True) is True

        # Add 5 unpinned items with max_history=3
        for idx in range(5):
            store.add_text(f"item-{idx}", max_history=3, timestamp=20.0 + idx)

        items = store.list_items()
        # Pinned item + 3 newest unpinned items = 4 total
        assert len(items) == 4
        assert items[0].id == pinned_item.id
        assert items[0].pinned is True
        assert [i.text_content for i in items[1:]] == ["item-4", "item-3", "item-2"]

        # Clear all preserves pinned
        deleted = store.clear_all()
        assert deleted == 3
        remaining = store.list_items()
        assert len(remaining) == 1
        assert remaining[0].id == pinned_item.id
    finally:
        store.close()


def test_toggle_pin_and_delete(tmp_path: Path) -> None:
    store = ClipboardStore(tmp_path / "history.db")
    try:
        item = store.add_text("hello")
        assert item is not None
        assert store.toggle_pinned(item.id) is True
        assert store.toggle_pinned(item.id) is False
        assert store.toggle_pinned(99999) is None
        assert store.delete_item(item.id) is True
        assert store.delete_item(item.id) is False
        assert store.list_items() == []
    finally:
        store.close()


def test_max_item_bytes_limit(tmp_path: Path) -> None:
    store = ClipboardStore(tmp_path / "history.db")
    try:
        oversized = "x" * 2048
        assert store.add_text(oversized, max_item_bytes=1024) is None
        assert store.stats()["total"] == 0
    finally:
        store.close()


def test_image_and_files_and_search(tmp_path: Path) -> None:
    store = ClipboardStore(tmp_path / "history.db")
    try:
        img_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"
        img = store.add_image(img_bytes, width=320, height=200, timestamp=50.0)
        assert img is not None
        assert img.kind == "image"
        assert img.image_width == 320
        assert img.image_height == 200
        assert img.blob_content == img_bytes

        # Dedup image
        img2 = store.add_image(img_bytes, width=320, height=200, timestamp=60.0)
        assert img2 is not None and img2.id == img.id

        files = store.add_files(["/home/user/report.pdf", "/home/user/notes.txt"], timestamp=70.0)
        assert files is not None
        assert files.kind == "files"
        assert files.file_paths == ["/home/user/report.pdf", "/home/user/notes.txt"]

        store.add_text("meeting agenda", timestamp=80.0)

        assert len(store.list_items("report.pdf")) == 1
        assert len(store.list_items("agenda")) == 1
        assert len(store.list_items("Image")) == 1
        assert len(store.list_items()) == 3
    finally:
        store.close()
