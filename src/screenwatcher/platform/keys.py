"""Platform-neutral hotkey parsing plus native key-code tables.

Hotkeys are written as ``Ctrl+Shift+S``. ``Ctrl`` always means the Control key,
including on macOS (Command is written ``Cmd``), so the same profile behaves
consistently across platforms and avoids clashing with standard Cmd shortcuts.
"""

from __future__ import annotations

from dataclasses import dataclass

MODIFIER_ORDER = ("ctrl", "alt", "shift", "cmd")
MODIFIER_LABELS = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Cmd"}
MODIFIER_ALIASES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "ctl": "ctrl",
    "alt": "alt",
    "option": "alt",
    "opt": "alt",
    "shift": "shift",
    "cmd": "cmd",
    "command": "cmd",
    "meta": "cmd",
    "super": "cmd",
    "win": "cmd",
    "windows": "cmd",
}
KEY_ALIASES = {
    "escape": "Esc",
    "esc": "Esc",
    "return": "Enter",
    "enter": "Enter",
    "space": "Space",
    "spacebar": "Space",
    "tab": "Tab",
    "backspace": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pgup": "PageUp",
    "pagedown": "PageDown",
    "pgdown": "PageDown",
    "pgdn": "PageDown",
    "left": "Left",
    "right": "Right",
    "up": "Up",
    "down": "Down",
    "insert": "Insert",
    "ins": "Insert",
    "minus": "-",
    "equal": "=",
    "equals": "=",
    "comma": ",",
    "period": ".",
    "slash": "/",
    "backslash": "\\",
    "semicolon": ";",
    "quote": "'",
    "grave": "`",
    "backquote": "`",
    "bracketleft": "[",
    "bracketright": "]",
}
PUNCTUATION_KEYS = set("-=,./\\;'`[]")

# Carbon virtual key codes (kVK_*), from HIToolbox/Events.h
MAC_KEY_CODES: dict[str, int] = {
    "A": 0x00, "S": 0x01, "D": 0x02, "F": 0x03, "H": 0x04, "G": 0x05, "Z": 0x06, "X": 0x07,
    "C": 0x08, "V": 0x09, "B": 0x0B, "Q": 0x0C, "W": 0x0D, "E": 0x0E, "R": 0x0F, "Y": 0x10,
    "T": 0x11, "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "=": 0x18,
    "9": 0x19, "7": 0x1A, "-": 0x1B, "8": 0x1C, "0": 0x1D, "]": 0x1E, "O": 0x1F, "U": 0x20,
    "[": 0x21, "I": 0x22, "P": 0x23, "Enter": 0x24, "L": 0x25, "J": 0x26, "'": 0x27, "K": 0x28,
    ";": 0x29, "\\": 0x2A, ",": 0x2B, "/": 0x2C, "N": 0x2D, "M": 0x2E, ".": 0x2F, "Tab": 0x30,
    "Space": 0x31, "`": 0x32, "Backspace": 0x33, "Esc": 0x35,
    "F1": 0x7A, "F2": 0x78, "F3": 0x63, "F4": 0x76, "F5": 0x60, "F6": 0x61, "F7": 0x62,
    "F8": 0x64, "F9": 0x65, "F10": 0x6D, "F11": 0x67, "F12": 0x6F, "F13": 0x69, "F14": 0x6B,
    "F15": 0x71, "F16": 0x6A, "F17": 0x40, "F18": 0x4F, "F19": 0x50, "F20": 0x5A,
    "Home": 0x73, "PageUp": 0x74, "Delete": 0x75, "End": 0x77, "PageDown": 0x79,
    "Left": 0x7B, "Right": 0x7C, "Down": 0x7D, "Up": 0x7E, "Insert": 0x72,
}  # fmt: skip

# Carbon modifier masks
MAC_MODIFIERS = {"cmd": 0x0100, "shift": 0x0200, "alt": 0x0800, "ctrl": 0x1000}

# Windows virtual-key codes
WIN_KEY_CODES: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{f"F{i}": 0x6F + i for i in range(1, 25)},
    "Esc": 0x1B, "Space": 0x20, "Tab": 0x09, "Enter": 0x0D, "Backspace": 0x08, "Delete": 0x2E,
    "Insert": 0x2D, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "Left": 0x25,
    "Up": 0x26, "Right": 0x27, "Down": 0x28, ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD,
    ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}  # fmt: skip

# RegisterHotKey modifier flags
WIN_MODIFIERS = {"alt": 0x0001, "ctrl": 0x0002, "shift": 0x0004, "cmd": 0x0008}
WIN_MOD_NOREPEAT = 0x4000


class HotkeyParseError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Hotkey:
    modifiers: frozenset[str]
    key: str

    def format(self) -> str:
        parts = [MODIFIER_LABELS[m] for m in MODIFIER_ORDER if m in self.modifiers]
        return "+".join([*parts, self.key])

    def __str__(self) -> str:
        return self.format()

    def mac_code(self) -> tuple[int, int]:
        if self.key not in MAC_KEY_CODES:
            raise HotkeyParseError(f"key {self.key!r} is not supported on macOS")
        mask = 0
        for modifier in self.modifiers:
            mask |= MAC_MODIFIERS[modifier]
        return MAC_KEY_CODES[self.key], mask

    def windows_code(self) -> tuple[int, int]:
        if self.key not in WIN_KEY_CODES:
            raise HotkeyParseError(f"key {self.key!r} is not supported on Windows")
        mask = WIN_MOD_NOREPEAT
        for modifier in self.modifiers:
            mask |= WIN_MODIFIERS[modifier]
        return WIN_KEY_CODES[self.key], mask


def _normalise_key(token: str) -> str:
    lowered = token.lower()
    if lowered in KEY_ALIASES:
        return KEY_ALIASES[lowered]
    if len(token) == 1:
        if token.isalnum():
            return token.upper()
        if token in PUNCTUATION_KEYS:
            return token
    if lowered.startswith("f") and lowered[1:].isdigit() and 1 <= int(lowered[1:]) <= 24:
        return f"F{int(lowered[1:])}"
    raise HotkeyParseError(f"unknown key {token!r}")


def parse_hotkey(text: str) -> Hotkey:
    """Parse ``Ctrl+Shift+S`` style text. A literal ``+`` key is not supported."""
    raw = text.strip()
    if not raw:
        raise HotkeyParseError("hotkey is empty")
    tokens = [t.strip() for t in raw.split("+")]
    if any(not t for t in tokens):
        raise HotkeyParseError(f"malformed hotkey {text!r}")
    *modifier_tokens, key_token = tokens
    modifiers: set[str] = set()
    for token in modifier_tokens:
        modifier = MODIFIER_ALIASES.get(token.lower())
        if modifier is None:
            raise HotkeyParseError(f"unknown modifier {token!r}")
        modifiers.add(modifier)
    if key_token.lower() in MODIFIER_ALIASES:
        raise HotkeyParseError("a hotkey needs a non-modifier key")
    key = _normalise_key(key_token)
    if not modifiers and not (key.startswith("F") and key[1:].isdigit()):
        raise HotkeyParseError("global hotkeys need at least one modifier (except function keys)")
    return Hotkey(frozenset(modifiers), key)
