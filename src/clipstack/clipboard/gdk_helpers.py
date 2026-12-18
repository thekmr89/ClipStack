"""Shared GTK4 Gdk.Clipboard reader/writer helpers for X11 and Wayland backends."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import urllib.parse
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject  # noqa: E402

from clipstack.clipboard.base import ClipboardCapture  # noqa: E402
from clipstack.privacy import is_excluded_app, is_sensitive_mime_list  # noqa: E402
from clipstack.storage import ClipboardItem  # noqa: E402

logger = logging.getLogger(__name__)

TEXT_MIME_CANDIDATES = (
    "text/plain;charset=utf-8",
    "UTF8_STRING",
    "text/plain",
    "STRING",
)
FILE_MIME_CANDIDATES = (
    "x-special/gnome-copied-files",
    "text/uri-list",
)
IMAGE_MIME_CANDIDATES = (
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/bmp",
    "image/tiff",
)


def parse_uri_list(raw_text: str, gnome_copied: bool = False) -> list[str]:
    """Parse text/uri-list or x-special/gnome-copied-files into local file paths."""
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if gnome_copied and lines and lines[0].lower() in {"copy", "cut"}:
        lines = lines[1:]
    paths: list[str] = []
    for line in lines:
        if line.startswith("#"):
            continue
        if line.startswith("file://"):
            parsed = urllib.parse.urlparse(line)
            path = urllib.parse.unquote(parsed.path)
            if path:
                paths.append(path)
        elif line.startswith("/"):
            paths.append(line)
    return paths


def set_gdk_clipboard_item(clipboard: Gdk.Clipboard, item: ClipboardItem) -> bool:
    """Populate a GTK4 Gdk.Clipboard from a ClipboardItem."""
    try:
        if item.kind == "text" and item.text_content is not None:
            clipboard.set(item.text_content)
            return True

        if item.kind == "image" and item.blob_content:
            provider = Gdk.ContentProvider.new_for_bytes(
                "image/png",
                GLib.Bytes.new(item.blob_content),
            )
            clipboard.set_content(provider)
            return True

        if item.kind == "files" and item.file_paths:
            uris = [Path(p).as_uri() for p in item.file_paths]
            uri_list = "\r\n".join(uris) + "\r\n"
            gnome_payload = "copy\n" + "\n".join(uris)
            plain_val = GObject.Value(str, "\n".join(item.file_paths))
            provider = Gdk.ContentProvider.new_union(
                [
                    Gdk.ContentProvider.new_for_bytes(
                        "x-special/gnome-copied-files",
                        GLib.Bytes.new(gnome_payload.encode("utf-8")),
                    ),
                    Gdk.ContentProvider.new_for_bytes(
                        "text/uri-list",
                        GLib.Bytes.new(uri_list.encode("utf-8")),
                    ),
                    Gdk.ContentProvider.new_for_value(plain_val),
                ]
            )
            clipboard.set_content(provider)
            return True
    except Exception as exc:
        logger.error("Failed to set clipboard item id=%s kind=%s: %s", item.id, item.kind, exc)
    return False


class GdkClipboardReader:
    """Async reader for Gdk.Clipboard with sensitivity checks and burst dedup."""

    def __init__(
        self,
        clipboard: Gdk.Clipboard,
        *,
        get_excluded_apps: Callable[[], list[str]],
        get_capture_images: Callable[[], bool],
        get_capture_files: Callable[[], bool],
        get_paused: Callable[[], bool],
        get_source_app: Callable[[], str | None],
        max_item_bytes: Callable[[], int],
        get_extra_targets: Callable[[], tuple[list[str], bytes | None]] | None = None,
    ) -> None:
        self._clipboard = clipboard
        self._get_excluded_apps = get_excluded_apps
        self._get_capture_images = get_capture_images
        self._get_capture_files = get_capture_files
        self._get_paused = get_paused
        self._get_source_app = get_source_app
        self._max_item_bytes = max_item_bytes
        self._get_extra_targets = get_extra_targets
        self._last_digest: str | None = None
        self._pending_timer_id: int | None = None
        self._on_capture: Callable[[ClipboardCapture], None] | None = None

    def schedule_read(self, on_capture: Callable[[ClipboardCapture], None]) -> None:
        """Debounce rapid multi-signal bursts (~40ms) then inspect clipboard formats."""
        self._on_capture = on_capture
        if self._pending_timer_id is not None:
            GLib.source_remove(self._pending_timer_id)
        self._pending_timer_id = GLib.timeout_add(45, self._run_read)

    def cancel(self) -> None:
        if self._pending_timer_id is not None:
            GLib.source_remove(self._pending_timer_id)
            self._pending_timer_id = None

    def _run_read(self) -> bool:
        self._pending_timer_id = None
        if self._get_paused() or self._clipboard.is_local():
            return False

        source_app = self._get_source_app()
        if is_excluded_app(source_app, self._get_excluded_apps()):
            logger.debug("Ignored clipboard update from excluded app")
            return False

        mime_types = list(self._clipboard.get_formats().get_mime_types())
        if not mime_types:
            return False

        # On X11, GDK filters out non-MIME atoms like x-kde-passwordManagerHint;
        # query raw X11 TARGETS so password-manager hints are never missed.
        if self._get_extra_targets is not None:
            extra_targets, extra_hint = self._get_extra_targets()
            if extra_targets and is_sensitive_mime_list(extra_targets, extra_hint):
                logger.debug("Ignored clipboard update due to sensitive X11 target atom")
                return False

        lower_map = {m.lower(): m for m in mime_types}
        if "x-kde-passwordmanagerhint" in lower_map:
            hint_mime = lower_map["x-kde-passwordmanagerhint"]
            self._clipboard.read_async(
                [hint_mime],
                GLib.PRIORITY_DEFAULT,
                None,
                self._on_hint_read,
                (mime_types, source_app),
            )
            return False

        if is_sensitive_mime_list(mime_types):
            logger.debug("Ignored clipboard update due to sensitive MIME hint")
            return False

        self._dispatch_content_read(mime_types, source_app)
        return False

    def _read_stream_async(
        self,
        stream: Gio.InputStream,
        max_bytes: int,
        on_done: Callable[[bytes | None], None],
    ) -> None:
        chunks: list[bytes] = []
        total = 0
        cancellable = Gio.Cancellable()
        timer_fired = False

        def _on_timeout() -> bool:
            nonlocal timer_fired
            timer_fired = True
            cancellable.cancel()
            return False

        timeout_id = GLib.timeout_add(1000, _on_timeout)

        def _finish(data: bytes | None) -> None:
            if not timer_fired:
                GLib.source_remove(timeout_id)
            with contextlib.suppress(Exception):
                stream.close_async(GLib.PRIORITY_DEFAULT, None, None, None)
            on_done(data)

        def _read_next() -> None:
            stream.read_bytes_async(
                min(65536, max_bytes - total + 1),
                GLib.PRIORITY_DEFAULT,
                cancellable,
                _on_chunk,
                None,
            )

        def _on_chunk(src: Gio.InputStream, res: Gio.AsyncResult, _ud: object) -> None:
            nonlocal total
            try:
                gbytes = src.read_bytes_finish(res)
                data = gbytes.get_data()
            except Exception:
                _finish(None)
                return
            if not data:
                _finish(b"".join(chunks))
                return
            total += len(data)
            if total > max_bytes:
                _finish(None)
                return
            chunks.append(bytes(data))
            _read_next()

        _read_next()

    def _on_hint_read(
        self,
        clipboard: Gdk.Clipboard,
        result: Gio.AsyncResult,
        user_data: tuple[list[str], str | None],
    ) -> None:
        mime_types, source_app = user_data
        try:
            stream, _ = clipboard.read_finish(result)
        except Exception:
            if not is_sensitive_mime_list(mime_types, b"secret"):
                self._dispatch_content_read(mime_types, source_app)
            return

        if stream is None:
            if not is_sensitive_mime_list(mime_types, b"secret"):
                self._dispatch_content_read(mime_types, source_app)
            return

        def _after_hint(hint_bytes: bytes | None) -> None:
            if is_sensitive_mime_list(mime_types, b"secret" if hint_bytes is None else hint_bytes):
                logger.debug("Ignored password-manager clipboard entry")
                return
            self._dispatch_content_read(mime_types, source_app)

        self._read_stream_async(stream, 128, _after_hint)

    def _dispatch_content_read(self, mime_types: list[str], source_app: str | None) -> None:
        mime_set = set(mime_types)

        # 1. File lists (e.g. Nautilus)
        if self._get_capture_files():
            for fm in FILE_MIME_CANDIDATES:
                if fm in mime_set:
                    self._clipboard.read_async(
                        [fm],
                        GLib.PRIORITY_DEFAULT,
                        None,
                        self._on_files_read,
                        (fm, source_app),
                    )
                    return

        has_text = any(tm in mime_set for tm in TEXT_MIME_CANDIDATES)
        has_image = any(im in mime_set for im in IMAGE_MIME_CANDIDATES)

        # 2. Pure image copy (screenshots, browser "Copy image")
        if self._get_capture_images() and has_image and not has_text:
            self._clipboard.read_texture_async(
                None,
                self._on_texture_read,
                source_app,
            )
            return

        # 3. Text
        if has_text:
            self._clipboard.read_text_async(None, self._on_text_read, source_app)
            return

        # 4. Fallback image if no text MIME matched
        if self._get_capture_images() and has_image:
            self._clipboard.read_texture_async(
                None,
                self._on_texture_read,
                source_app,
            )

    def _emit_if_new(self, digest_prefix: str, payload: bytes, capture: ClipboardCapture) -> None:
        digest = hashlib.sha256(digest_prefix.encode() + payload).hexdigest()
        if digest == self._last_digest:
            return
        self._last_digest = digest
        if self._on_capture is not None:
            self._on_capture(capture)

    def _on_text_read(
        self, clipboard: Gdk.Clipboard, result: Gio.AsyncResult, source_app: str | None
    ) -> None:
        try:
            text = clipboard.read_text_finish(result)
        except Exception as exc:
            logger.debug("Clipboard text read failed: %s", exc)
            return
        if not text:
            return
        raw = text.encode("utf-8", errors="replace")
        if len(raw) > self._max_item_bytes():
            logger.info("Skipped oversized text clipboard entry (%d bytes)", len(raw))
            return
        self._emit_if_new(
            "text:",
            raw,
            ClipboardCapture(
                kind="text",
                mime_type="text/plain;charset=utf-8",
                text=text,
                source_app=source_app,
            ),
        )

    def _on_texture_read(
        self, clipboard: Gdk.Clipboard, result: Gio.AsyncResult, source_app: str | None
    ) -> None:
        try:
            texture = clipboard.read_texture_finish(result)
        except Exception as exc:
            logger.debug("Clipboard image read failed: %s", exc)
            return
        if texture is None:
            return
        png_gbytes = texture.save_to_png_bytes()
        png_bytes = bytes(png_gbytes.get_data() or b"")
        if not png_bytes or len(png_bytes) > self._max_item_bytes():
            logger.info("Skipped image clipboard entry (%d bytes)", len(png_bytes))
            return
        self._emit_if_new(
            "image:",
            png_bytes,
            ClipboardCapture(
                kind="image",
                mime_type="image/png",
                png_bytes=png_bytes,
                width=texture.get_width(),
                height=texture.get_height(),
                source_app=source_app,
            ),
        )

    def _on_files_read(
        self,
        clipboard: Gdk.Clipboard,
        result: Gio.AsyncResult,
        user_data: tuple[str, str | None],
    ) -> None:
        mime_used, source_app = user_data
        try:
            stream, _ = clipboard.read_finish(result)
        except Exception as exc:
            logger.debug("Clipboard files read failed: %s", exc)
            return
        if stream is None:
            return

        def _after_files(raw: bytes | None) -> None:
            if not raw:
                return
            paths = parse_uri_list(
                raw.decode("utf-8", errors="replace"),
                gnome_copied=(mime_used == "x-special/gnome-copied-files"),
            )
            if not paths:
                return
            norm = "\n".join(paths).encode("utf-8")
            self._emit_if_new(
                "files:",
                norm,
                ClipboardCapture(
                    kind="files",
                    mime_type="text/uri-list",
                    file_paths=paths,
                    source_app=source_app,
                ),
            )

        self._read_stream_async(stream, self._max_item_bytes(), _after_files)
