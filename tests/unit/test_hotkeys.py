"""Hotkey parsing and native key-code tables."""

from __future__ import annotations

import pytest

from screenwatcher.platform.keys import (
    MAC_KEY_CODES,
    MAC_MODIFIERS,
    WIN_KEY_CODES,
    WIN_MOD_NOREPEAT,
    WIN_MODIFIERS,
    Hotkey,
    HotkeyParseError,
    parse_hotkey,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ctrl+Shift+S", "Ctrl+Shift+S"),
        ("shift+ctrl+s", "Ctrl+Shift+S"),
        ("Control+Option+Command+X", "Ctrl+Alt+Cmd+X"),
        ("ctl+meta+1", "Ctrl+Cmd+1"),
        ("Ctrl+Shift+Escape", "Ctrl+Shift+Esc"),
        ("Alt+Return", "Alt+Enter"),
        ("Win+PgDn", "Cmd+PageDown"),
        ("F9", "F9"),
        ("shift+f12", "Shift+F12"),
        ("Ctrl+-", "Ctrl+-"),
        ("Ctrl+slash", "Ctrl+/"),
        (" Ctrl + Shift + D ", "Ctrl+Shift+D"),
    ],
)
def test_parse_and_format(text, expected):
    assert parse_hotkey(text).format() == expected


@pytest.mark.parametrize(
    "text",
    ["", "   ", "Ctrl+", "Ctrl++S", "Ctrl+Shift", "Hyper+S", "Ctrl+NotAKey", "S", "Ctrl+F25"],
)
def test_invalid_hotkeys(text):
    with pytest.raises(HotkeyParseError):
        parse_hotkey(text)


def test_function_keys_need_no_modifier():
    assert parse_hotkey("F5") == Hotkey(frozenset(), "F5")


def test_mac_codes():
    key, mask = parse_hotkey("Ctrl+Shift+S").mac_code()
    assert key == MAC_KEY_CODES["S"] == 0x01
    assert mask == MAC_MODIFIERS["ctrl"] | MAC_MODIFIERS["shift"]
    assert parse_hotkey("Ctrl+Shift+Esc").mac_code()[0] == 0x35


def test_windows_codes():
    key, mask = parse_hotkey("Ctrl+Shift+Esc").windows_code()
    assert key == WIN_KEY_CODES["Esc"] == 0x1B
    assert mask == WIN_MOD_NOREPEAT | WIN_MODIFIERS["ctrl"] | WIN_MODIFIERS["shift"]
    assert parse_hotkey("Alt+F4").windows_code()[0] == 0x73
    assert parse_hotkey("Ctrl+A").windows_code()[0] == ord("A")


def test_every_mac_key_has_windows_code_where_meaningful():
    missing = {k for k in MAC_KEY_CODES if k not in WIN_KEY_CODES}
    assert missing <= {"F13", "F14", "F15", "F16", "F17", "F18", "F19", "F20"} or not missing


def test_unsupported_key_code_errors():
    hotkey = Hotkey(frozenset({"ctrl"}), "F24")
    with pytest.raises(HotkeyParseError):
        hotkey.mac_code()
    assert hotkey.windows_code()[0] == 0x87
