"""Abstract clipboard backend interface and shared data structures."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from clipstack.storage import ClipboardItem


@dataclass(frozen=True)
class ClipboardCapture:
    """Normalized payload captured from the system clipboard."""

    kind: str  # "text" | "image" | "files"
    mime_type: str
    text: str | None = None
    png_bytes: bytes | None = None
    width: int | None = None
    height: int | None = None
    file_paths: list[str] | None = None
    source_app: str | None = None


@dataclass(frozen=True)
class PasteResult:
    """Outcome of setting the clipboard and attempting auto-paste."""

    clipboard_set: bool
    auto_pasted: bool
    message: str


class ClipboardBackend(ABC):
    """Swappable clipboard monitoring & paste backend interface."""

    backend_name: str = "base"
    is_wayland: bool = False

    @abstractmethod
    def start(self, on_capture: Callable[[ClipboardCapture], None]) -> None:
        """Begin event-driven clipboard monitoring."""

    @abstractmethod
    def stop(self) -> None:
        """Stop clipboard monitoring and clean up resources."""

    @abstractmethod
    def capture_active_window(self) -> str | None:
        """Capture an identifier for the currently focused application window."""

    @abstractmethod
    def set_clipboard(self, item: ClipboardItem) -> bool:
        """Write a history item back onto the system clipboard."""

    @abstractmethod
    def trigger_paste(
        self,
        target_window: str | None,
        *,
        auto_paste: bool = True,
        target_app_class: str | None = None,
    ) -> PasteResult:
        """Attempt to paste into target_window, returning explicit status."""

    def get_active_app_name(self) -> str | None:
        """Return the active application's name/class if detectable."""
        return None

    def get_status(self) -> dict[str, object]:
        """Return diagnostic status about the backend."""
        return {"backend": self.backend_name, "is_wayland": self.is_wayland}
