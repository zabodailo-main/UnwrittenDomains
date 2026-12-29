"""Reusable terminal/readline-style single-line editor with command history."""

from __future__ import annotations

from collections.abc import Iterable


def visible_window(text: str, cursor: int, avail: int) -> tuple[str, int]:
    """Return ``(visible_slice, relative_cursor)`` fitting ``text`` into ``avail`` columns.

    When the text fits, returns ``(text, cursor)``. Otherwise anchors the tail when
    the cursor sits at the end (matching classic prompt behavior) and applies a
    dynamic safety margin while moving left or right through longer input so edge
    characters stay visible without clipping.
    """
    avail = max(1, avail)
    pos = max(0, min(cursor, len(text)))
    if len(text) < avail:
        return text, pos
    # Reserve one column for the trailing underscore cursor when at end of line.
    if pos >= len(text):
        start = max(0, len(text) - (avail - 1))
        return text[start:], pos - start
    margin = min(avail - 1, min(4, max(1, avail // 5)))
    start = max(0, min(len(text) - avail, pos - (avail - 1 - margin)))
    return text[start : start + avail], pos - start


class LineEditor:
    """In-place line buffer with cursor movement, kill/yank, and command history."""

    def __init__(
        self,
        buf: list[str] | None = None,
        history: list[str] | None = None,
        *,
        max_len: int = 200,
        max_history: int = 200,
    ) -> None:
        self.buf: list[str] = buf if buf is not None else []
        self.history: list[str] = history if history is not None else []
        self.max_len = max_len
        self.max_history = max_history
        self.cursor: int = len(self.buf)
        self.history_idx: int | None = None
        self.saved_draft: str = ""
        self.kill_ring: str = ""

    @property
    def text(self) -> str:
        return "".join(self.buf)

    def _clamp_cursor(self) -> None:
        self.cursor = max(0, min(self.cursor, len(self.buf)))

    def clear(self) -> None:
        self.buf.clear()
        self.cursor = 0
        self.history_idx = None
        self.saved_draft = ""

    def set_text(self, value: str) -> None:
        self.buf[:] = list(value[: self.max_len])
        self.cursor = len(self.buf)

    def seed_history(self, entries: Iterable[str]) -> None:
        """Populate history once (if empty), deduplicating consecutive repeats."""
        if self.history:
            return
        seeded: list[str] = []
        for raw in entries:
            item = raw.strip()
            if not item:
                continue
            if seeded and seeded[-1] == item:
                continue
            seeded.append(item)
        if self.max_history > 0 and len(seeded) > self.max_history:
            seeded = seeded[-self.max_history :]
        self.history.extend(seeded)

    def record_history(self, text: str) -> None:
        """Append ``text`` to history if non-empty and not equal to the latest entry."""
        cleaned = text.strip()
        if cleaned and (not self.history or self.history[-1] != cleaned):
            self.history.append(cleaned)
            if self.max_history > 0 and len(self.history) > self.max_history:
                del self.history[: len(self.history) - self.max_history]
        self.history_idx = None
        self.saved_draft = ""

    def insert(self, ch: str) -> None:
        self._clamp_cursor()
        for c in ch:
            if len(self.buf) >= self.max_len:
                break
            self.buf.insert(self.cursor, c)
            self.cursor += 1

    def backspace(self) -> None:
        self._clamp_cursor()
        if self.cursor > 0:
            del self.buf[self.cursor - 1]
            self.cursor -= 1

    def delete_char(self) -> None:
        self._clamp_cursor()
        if self.cursor < len(self.buf):
            del self.buf[self.cursor]

    def move_left(self) -> None:
        self._clamp_cursor()
        if self.cursor > 0:
            self.cursor -= 1

    def move_right(self) -> None:
        self._clamp_cursor()
        if self.cursor < len(self.buf):
            self.cursor += 1

    def move_home(self) -> None:
        self.cursor = 0

    def move_end(self) -> None:
        self.cursor = len(self.buf)

    def move_word_left(self) -> None:
        self._clamp_cursor()
        i = self.cursor
        while i > 0 and not self.buf[i - 1].isalnum():
            i -= 1
        while i > 0 and self.buf[i - 1].isalnum():
            i -= 1
        self.cursor = i

    def move_word_right(self) -> None:
        self._clamp_cursor()
        n = len(self.buf)
        i = self.cursor
        while i < n and not self.buf[i].isalnum():
            i += 1
        while i < n and self.buf[i].isalnum():
            i += 1
        self.cursor = i

    def delete_word_backward(self) -> None:
        """Readline ``unix-word-rubout`` (Ctrl+W): kill whitespace then non-whitespace."""
        self._clamp_cursor()
        i = self.cursor
        while i > 0 and self.buf[i - 1].isspace():
            i -= 1
        while i > 0 and not self.buf[i - 1].isspace():
            i -= 1
        if i < self.cursor:
            self.kill_ring = "".join(self.buf[i : self.cursor])
            del self.buf[i : self.cursor]
            self.cursor = i

    def delete_alnum_word_backward(self) -> None:
        """Readline ``backward-kill-word`` (Alt+Backspace): kill non-alnum then alnum."""
        self._clamp_cursor()
        i = self.cursor
        while i > 0 and not self.buf[i - 1].isalnum():
            i -= 1
        while i > 0 and self.buf[i - 1].isalnum():
            i -= 1
        if i < self.cursor:
            self.kill_ring = "".join(self.buf[i : self.cursor])
            del self.buf[i : self.cursor]
            self.cursor = i

    def delete_word_forward(self) -> None:
        """Readline ``kill-word`` (Alt+D): kill non-alnum then alnum to the right."""
        self._clamp_cursor()
        n = len(self.buf)
        j = self.cursor
        while j < n and not self.buf[j].isalnum():
            j += 1
        while j < n and self.buf[j].isalnum():
            j += 1
        if j > self.cursor:
            self.kill_ring = "".join(self.buf[self.cursor : j])
            del self.buf[self.cursor : j]

    def kill_to_start(self) -> None:
        self._clamp_cursor()
        if self.cursor > 0:
            self.kill_ring = "".join(self.buf[: self.cursor])
            del self.buf[: self.cursor]
            self.cursor = 0

    def kill_to_end(self) -> None:
        self._clamp_cursor()
        if self.cursor < len(self.buf):
            self.kill_ring = "".join(self.buf[self.cursor :])
            del self.buf[self.cursor :]

    def yank(self) -> None:
        if not self.kill_ring:
            return
        self._clamp_cursor()
        space = max(0, self.max_len - len(self.buf))
        if space <= 0:
            return
        chunk = list(self.kill_ring[:space])
        self.buf[self.cursor : self.cursor] = chunk
        self.cursor += len(chunk)

    def transpose_chars(self) -> None:
        self._clamp_cursor()
        n = len(self.buf)
        if n < 2 or self.cursor == 0:
            return
        if self.cursor == n:
            self.buf[-2], self.buf[-1] = self.buf[-1], self.buf[-2]
        else:
            self.buf[self.cursor - 1], self.buf[self.cursor] = (
                self.buf[self.cursor],
                self.buf[self.cursor - 1],
            )
            self.cursor += 1

    def history_prev(self) -> None:
        if not self.history:
            return
        if self.history_idx is None:
            self.saved_draft = self.text
            self.history_idx = len(self.history) - 1
        elif self.history_idx > 0:
            self.history_idx -= 1
        self.set_text(self.history[self.history_idx])

    def history_next(self) -> None:
        if self.history_idx is None:
            return
        if self.history_idx < len(self.history) - 1:
            self.history_idx += 1
            self.set_text(self.history[self.history_idx])
        else:
            self.history_idx = None
            self.set_text(self.saved_draft)

    def handle_key(self, key: str) -> bool:
        """Process a history/editing key. Returns ``True`` if consumed."""
        if key in ("UP", "\x10"):
            self.history_prev()
            return True
        if key in ("DOWN", "\x0e"):
            self.history_next()
            return True
        if key in ("LEFT", "\x02"):
            self.move_left()
            return True
        if key in ("RIGHT", "\x06"):
            self.move_right()
            return True
        if key in ("CTRL_LEFT", "ALT_B"):
            self.move_word_left()
            return True
        if key in ("CTRL_RIGHT", "ALT_F"):
            self.move_word_right()
            return True
        if key in ("HOME", "\x01"):
            self.move_home()
            return True
        if key in ("END", "\x05"):
            self.move_end()
            return True
        if key in ("BACKSPACE", "BS", "\x7f", "\b"):
            self.backspace()
            return True
        if key in ("DELETE", "\x04"):
            self.delete_char()
            return True
        if key == "\x17":
            self.delete_word_backward()
            return True
        if key == "ALT_BACKSPACE":
            self.delete_alnum_word_backward()
            return True
        if key == "ALT_D":
            self.delete_word_forward()
            return True
        if key == "\x15":
            self.kill_to_start()
            return True
        if key == "\x0b":
            self.kill_to_end()
            return True
        if key == "\x19":
            self.yank()
            return True
        if key == "\x14":
            self.transpose_chars()
            return True
        return False
