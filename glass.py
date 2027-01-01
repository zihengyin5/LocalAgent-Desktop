"""Windows backdrops and selection policy. Safe to import without Qt."""

import ctypes as ct
import sys

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWCP_ROUND = 2
DWMWA_COLOR_NONE = 0xFFFFFFFE
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2
DWMSBT_TRANSIENTWINDOW = 3
WCA_ACCENT_POLICY = 19
ACCENT_DISABLED = 0
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4


def pack_argb(alpha: int, red: int, green: int, blue: int) -> int:
    return int.from_bytes(bytes((alpha, red, green, blue)), "big")


def accent_tint(argb: int) -> int:
    """ACCENT_POLICY expects AABBGGRR, unlike Qt's AARRGGBB."""
    a, r, g, b = argb.to_bytes(4, "big")
    return pack_argb(a, b, g, r)


def backdrop_type(name: str) -> int:
    return {"acrylic": DWMSBT_TRANSIENTWINDOW, "mica": DWMSBT_MAINWINDOW}[name]


def decide_mode(platform: str, env_override: str | None, native_status: str) -> str:
    override = (env_override or "auto").strip().lower()
    if override in ("painted", "off"):
        return override
    if platform == "win32" and native_status in ("acrylic", "mica", "accent-acrylic"):
        return "native"
    # Even an explicit native request must leave a usable window on failure.
    return "painted"


class MARGINS(ct.Structure):
    _fields_ = [(edge, ct.c_int32) for edge in ("left", "right", "top", "bottom")]


class ACCENT_POLICY(ct.Structure):
    _fields_ = [("AccentState", ct.c_uint32), ("AccentFlags", ct.c_uint32),
                ("GradientColor", ct.c_uint32), ("AnimationId", ct.c_uint32)]


class WINDOWCOMPOSITIONATTRIBDATA(ct.Structure):
    _fields_ = [("Attrib", ct.c_int32), ("pvData", ct.POINTER(ACCENT_POLICY)),
                ("cbData", ct.c_size_t)]


def _apply_dwm(hwnd: int, dark: bool, kind: int) -> bool:
    dwm = ct.WinDLL("dwmapi")
    extend = dwm.DwmExtendFrameIntoClientArea
    extend.argtypes = [ct.c_void_p, ct.POINTER(MARGINS)]
    extend.restype = ct.c_int32
    attribute = dwm.DwmSetWindowAttribute
    attribute.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_uint32]
    attribute.restype = ct.c_int32

    def set_value(key, value):
        data = ct.c_uint32(value)
        return attribute(hwnd, key, ct.byref(data), ct.sizeof(data)) >= 0

    margins = MARGINS(-1, -1, -1, -1)
    if extend(hwnd, ct.byref(margins)) < 0:
        return False
    # Older builds can reject individual cosmetic attributes.
    set_value(DWMWA_USE_IMMERSIVE_DARK_MODE, int(dark))
    set_value(DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
    set_value(DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE)
    return set_value(DWMWA_SYSTEMBACKDROP_TYPE, kind)


def _apply_accent(hwnd: int, argb: int) -> bool:
    apply = ct.WinDLL("user32").SetWindowCompositionAttribute
    apply.argtypes = [ct.c_void_p, ct.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
    apply.restype = ct.c_int32
    policy = ACCENT_POLICY(ACCENT_ENABLE_ACRYLICBLURBEHIND, 2, accent_tint(argb), 0)
    data = WINDOWCOMPOSITIONATTRIBDATA(WCA_ACCENT_POLICY, ct.pointer(policy), ct.sizeof(policy))
    return bool(apply(hwnd, ct.byref(data)))


def apply_native_glass(hwnd: int, *, dark: bool, backdrop: str = "acrylic",
                       tint_argb: int | None = None) -> str:
    """Try system material first, then the Windows 10 acrylic policy."""
    if sys.platform != "win32":
        return "unavailable: not Windows"
    try:
        if not hwnd:
            return "unavailable: invalid HWND"
        kind = backdrop_type(backdrop)
        try:
            if _apply_dwm(hwnd, dark, kind):
                return backdrop
        except (AttributeError, OSError):
            pass  # Missing DWM API. Try user32 independently.
        if tint_argb is None:
            tint_argb = 0x99101830 if dark else 0x99EDF5FF
        if _apply_accent(hwnd, tint_argb):
            return "accent-acrylic"
        return "unavailable: Windows rejected both backdrops"
    except Exception as exc:
        return f"unavailable: {exc}"


def clear_native_glass(hwnd: int) -> str:
    """Best-effort removal of a previously applied native backdrop.

    Used when low-performance mode turns on mid-session: the solid
    fill would hide acrylic anyway, but DWM should stop compositing
    the blur behind it. Failure is harmless and reported, not raised.
    """
    if sys.platform != "win32":
        return "unavailable: not Windows"
    if not hwnd:
        return "unavailable: invalid HWND"
    cleared = False
    try:
        dwm = ct.WinDLL("dwmapi")
        attribute = dwm.DwmSetWindowAttribute
        attribute.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_uint32]
        attribute.restype = ct.c_int32
        data = ct.c_uint32(DWMSBT_NONE)
        cleared = attribute(
            hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ct.byref(data),
            ct.sizeof(data)) >= 0
    except (AttributeError, OSError):
        pass
    try:
        apply = ct.WinDLL("user32").SetWindowCompositionAttribute
        apply.argtypes = [ct.c_void_p, ct.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
        apply.restype = ct.c_int32
        policy = ACCENT_POLICY(ACCENT_DISABLED, 0, 0, 0)
        data = WINDOWCOMPOSITIONATTRIBDATA(
            WCA_ACCENT_POLICY, ct.pointer(policy), ct.sizeof(policy))
        cleared = bool(apply(hwnd, ct.byref(data))) or cleared
    except (AttributeError, OSError):
        pass
    return "cleared" if cleared else "unavailable: Windows rejected clear"
