"""Shared Qt logical pixels, material colors and finite interaction timings.

The initial theme is resolved at import, before any stylesheet or icon is
built: LOCALAGENT_THEME (dark/light/auto) wins, then the persisted
settings.json choice, then the Windows app theme. After that, set_theme()
switches live without a restart: THEME, METRICS and LIGHTS are shared
containers mutated in place, so every module that imported them sees the
new palette at its next paint. Artifacts frozen at construction time
(stylesheet text, icon pixmaps, cached backgrounds, rendered HTML) are
rebuilt by the caller; see Window.apply_theme in main.py.
"""
import json
import os
import sys
from pathlib import Path

_DARK = {
    "window": "#101923", "surface": "#192738", "chat": "#121f30",
    "text": "#f2f6fc", "muted": "#bdcde0", "accent": "#81e6cf",
    "accent_hover": "#a2f2de", "accent_pressed": "#61c8b2", "ink": "#092f34",
    "border": "#465670", "border_strong": "#788fa9",
    "hover": "#32465c", "pressed": "#142236", "selected": "#304c61",
    "disabled_bg": "#232939", "disabled_text": "#a5b6cb",
    "warning": "#ffce8a", "error": "#ffacb5", "success": "#8eeace",
    "busy": "#b1d7ff", "code_bg": "#0b1522", "code_text": "#e0eaff",
    "user": "#8eeace", "assistant": "#b1d7ff", "tool": "#ffce8a",
    "danger": "#ffc0c7", "danger_bg": "#502c39", "danger_border": "#ad5965",
    "edge": "rgba(207,232,255,40)", "rim": "rgba(233,246,255,79)",
    "sheet": "rgba(10,21,36,150)", "panel": "rgba(26,42,60,160)",
    "control": "rgba(26,42,60,125)", "field": "rgba(8,19,34,110)",
    # Painted (non-stylesheet) surfaces; 8-digit hex is #AARRGGBB for QColor.
    "tint_rgb": "13,22,34", "rim_color": "#e9f6ff",
    "overlay": "#14ffffff", "track": "#2dffffff",
    "card_bg": "#08ffffff", "card_hover": "#12ffffff",
    "card_selected": "#2681e6cf", "card_edge": "#22cfe8ff",
    "card_edge_hover": "#48cfe8ff", "card_edge_selected": "#9681e6cf",
    "list_top": "rgba(255,255,255,16)", "list_bottom": "rgba(8,19,34,72)",
    "scroll_handle": "rgba(212,230,248,82)",
    "selection": "#395f7c", "selection_text": "white",
}
_LIGHT = {
    "window": "#e8eef5", "surface": "#f4f8fc", "chat": "#eef3f9",
    "text": "#16283c", "muted": "#425a74", "accent": "#0b7a63",
    "accent_hover": "#0a6b57", "accent_pressed": "#085c4b", "ink": "#ffffff",
    "border": "#a9bfd4", "border_strong": "#64809e",
    "hover": "#d7e4f0", "pressed": "#c3d5e8", "selected": "#bfd9ea",
    "disabled_bg": "#dde6ef", "disabled_text": "#54687e",
    "warning": "#8a5a00", "error": "#b3263a", "success": "#0b7a63",
    "busy": "#1d5fa8", "code_bg": "#e3ebf4", "code_text": "#1c2b3a",
    "user": "#0b7a63", "assistant": "#1d5fa8", "tool": "#8a5a00",
    "danger": "#b3263a", "danger_bg": "#f6d9de", "danger_border": "#cf7d8b",
    "edge": "rgba(70,100,135,55)", "rim": "rgba(255,255,255,190)",
    "sheet": "rgba(248,251,255,165)", "panel": "rgba(240,246,252,175)",
    "control": "rgba(235,242,250,140)", "field": "rgba(255,255,255,150)",
    "tint_rgb": "238,244,250", "rim_color": "#ffffff",
    "overlay": "#120f2233", "track": "#260f2233",
    "card_bg": "#0a0f2233", "card_hover": "#140f2233",
    "card_selected": "#2e0b7a63", "card_edge": "#2e466487",
    "card_edge_hover": "#4d466487", "card_edge_selected": "#8c0b7a63",
    "list_top": "rgba(255,255,255,120)", "list_bottom": "rgba(190,208,228,90)",
    "scroll_handle": "rgba(70,100,135,110)",
    "selection": "#2f6ea8", "selection_text": "white",
}
THEMES = {"dark": _DARK, "light": _LIGHT}


def _luminance(hex_color):
    """WCAG 2.x relative luminance of an opaque ``#rrggbb`` color."""
    value = hex_color.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
              for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(foreground, background):
    """WCAG contrast ratio (1..21) between two opaque ``#rrggbb`` colors.

    Translucent glass surfaces composite over unknown backdrops, so
    the locked pairs in the tests use the opaque window/surface/chat
    bases the glass tints are derived from.
    """
    first, second = _luminance(foreground), _luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def _saved_theme():
    try:
        # settings.json is DPAPI-encrypted on Windows; reading the
        # raw JSON outer layer saw only the envelope and always
        # fell back to auto (dark choice restarted as light).
        from storage import read_json
        path = Path.home() / ".localagent-desktop" / "settings.json"
        data = read_json(path)
        if isinstance(data, dict) and data.get("theme") in ("dark", "light", "auto"):
            return data["theme"]
    except (OSError, ValueError):
        pass
    return "auto"


def _system_theme():
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                # AppsUseLightTheme: 1 = light apps, 0 = dark apps.
                return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
        except OSError:
            pass
    return "dark"


def resolve_theme(choice=None):
    choice = (choice or os.getenv("LOCALAGENT_THEME") or _saved_theme()).strip().lower()
    if choice in THEMES:
        return choice
    return _system_theme()


THEME_NAME = resolve_theme()
# One shared dict for the process lifetime: set_theme() rewrites its
# contents instead of rebinding, so `from design import THEME` holders
# (ui, glass_widgets, rendering, main) all observe a live switch.
THEME = dict(THEMES[THEME_NAME])
FONTS = ('"Segoe UI Variable Text","Segoe UI","Noto Sans","Microsoft YaHei UI",'
         '"Yu Gothic UI","Noto Sans CJK SC","Noto Sans CJK JP",sans-serif')
MONO = '"Cascadia Mono","Consolas","DejaVu Sans Mono",monospace'
TYPE = dict(small=12, label=13, body=14, reading=16, heading=20, brand=22)
SPACE = dict(xs=4, sm=8, md=12, lg=16, xl=20, page=24)
RADIUS = dict(item=8, control=10, card=14, sheet=20)
SHADOW = (24, 5, (2, 9, 20, 72))
MOTION = dict(hover=130, press=80, panel=190, stream=40, loading=480,
              scroll=300, popup=150, select=170)
_METRICS = {
    "dark": ("#81e6cf", "#95c9f7", "#b9bffe", "#a1dce6"),
    "light": ("#0b7a63", "#1d5fa8", "#5a54c9", "#0e7d8c"),
}
# A handful of broad ambient lights for the software fallback only.
_LIGHTS = {
    "dark": (
        (0.04, 0.06, .61, .85, -24, "#235761"),
        (0.95, 0.04, .63, .79, 20, "#3b4a71"),
        (0.35, 1.08, .72, .64, -15, "#283f5d"),
        (1.03, 1.05, .54, .64, -20, "#195159"),
    ),
    "light": (
        (0.04, 0.06, .61, .85, -24, "#bfe3da"),
        (0.95, 0.04, .63, .79, 20, "#c9d9f2"),
        (0.35, 1.08, .72, .64, -15, "#d3e2f2"),
        (1.03, 1.05, .54, .64, -20, "#c2e6dd"),
    ),
}
# Lists, not tuples, for the same reason THEME is a shared dict:
# set_theme() slice-assigns them so existing importers stay current.
# Treat them as read-only outside this module.
METRICS = list(_METRICS[THEME_NAME])
LIGHTS = list(_LIGHTS[THEME_NAME])


def set_theme(choice):
    """Switch the live palette to ``choice`` (dark/light/auto) and return
    the resolved theme name ("dark" or "light").

    An explicit choice wins over LOCALAGENT_THEME; "auto" resolves
    against the system theme at call time (a later OS switch is picked
    up on the next selection or launch, not watched continuously).
    Only the shared containers change here — frozen artifacts are the
    caller's job to rebuild. GUI thread only, like the rest of the UI.
    """
    global THEME_NAME
    name = resolve_theme(choice)
    THEME_NAME = name
    THEME.clear()
    THEME.update(THEMES[name])
    METRICS[:] = _METRICS[name]
    LIGHTS[:] = _LIGHTS[name]
    return name
GLASS_OPACITY = dict(default=62, minimum=30, maximum=95)


def clamp_glass_opacity(value):
    """Panel glass opacity percent; anything unusable falls back to default."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return GLASS_OPACITY["default"]
    return max(GLASS_OPACITY["minimum"],
               min(GLASS_OPACITY["maximum"], round(value)))


SIDEBAR = (212, 244, 312)
PANEL_SIZE = (620, 490)
COMPACT = 980
COLLAPSE = 900
SHORT = 690

_motion = None
_low_performance = False


def set_low_performance(enabled):
    """Explicit user switch (Settings): solid backdrop, no animation.

    Process-wide like the theme: every widget consults motion_enabled()
    and GlassBackdrop.activate() at use time, so toggling applies to the
    running window without a restart. The caller persists the choice.
    """
    global _low_performance
    _low_performance = enabled is True
    return _low_performance


def low_performance():
    return _low_performance


def low_performance_effects(enabled):
    """What the switch degrades, as data so UI and tests agree."""
    if enabled:
        return {"glass": "off", "motion": False, "shadow": False,
                "stream_ms": 120}
    return {"glass": "auto", "motion": True, "shadow": True,
            "stream_ms": MOTION["stream"]}


def glass_mode_for(low_perf, override):
    """Backdrop mode forced by the switch/env, or None to try native.

    Low-performance wins over every override: solid fill, no acrylic
    blur, no painted lights. Env painted/off keep their old meaning.
    """
    if low_perf:
        return "off"
    override = (override or "auto").strip().lower()
    return override if override in ("painted", "off") else None


def motion_enabled():
    """False for low-performance mode, painted/off glass,
    LOCALAGENT_MOTION=off, or when Windows client-area animation is
    disabled (the OS reduced-motion signal)."""
    global _motion
    if _low_performance:
        return False
    if os.getenv("LOCALAGENT_GLASS", "auto").strip().lower() in ("off", "painted"):
        return False
    motion_env = os.getenv("LOCALAGENT_MOTION", "auto").strip().lower()
    if motion_env in ("off", "0", "false"):
        return False
    if motion_env in ("on", "1", "true"):
        # Explicit opt-in wins over the cached OS signal (Windows CI
        # runners disable client-area animation).
        return True
    if _motion is not None:
        return _motion
    if sys.platform == "win32":
        try:
            import ctypes
            enabled = ctypes.c_int(1)
            # SPI_GETCLIENTAREAANIMATION = 0x1042
            ok = ctypes.windll.user32.SystemParametersInfoW(
                0x1042, 0, ctypes.byref(enabled), 0)
            _motion = not ok or bool(enabled.value)
        except (AttributeError, OSError):
            _motion = True
    else:
        _motion = True
    return _motion
