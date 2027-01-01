"""Shared Qt logical pixels, material colors and finite interaction timings."""
import os

THEME = {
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
}
FONTS = ('"Segoe UI Variable Text","Segoe UI","Noto Sans","Microsoft YaHei UI",'
         '"Yu Gothic UI","Noto Sans CJK SC","Noto Sans CJK JP",sans-serif')
MONO = '"Cascadia Mono","Consolas","DejaVu Sans Mono",monospace'
TYPE = dict(small=12, label=13, body=14, reading=16, heading=20, brand=22)
SPACE = dict(xs=4, sm=8, md=12, lg=16, xl=20, page=24)
RADIUS = dict(control=10, card=14, sheet=20)
SHADOW = (24, 5, (2, 9, 20, 72))
MOTION = dict(hover=130, press=80, panel=190, stream=40, loading=480,
              scroll=300, popup=150, select=170)
METRICS = ("#81e6cf", "#95c9f7", "#b9bffe", "#a1dce6")
# A handful of broad ambient lights for the software fallback only.
LIGHTS = (
    (0.04, 0.06, .61, .85, -24, "#235761"),
    (0.95, 0.04, .63, .79, 20, "#3b4a71"),
    (0.35, 1.08, .72, .64, -15, "#283f5d"),
    (1.03, 1.05, .54, .64, -20, "#195159"),
)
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


def motion_enabled():
    return os.getenv("LOCALAGENT_GLASS", "auto").strip().lower() not in ("off", "painted")
