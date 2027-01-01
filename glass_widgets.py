"""Qt surfaces and vector control icons for the desktop window."""

import os
import sys

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, QRectF, QVariantAnimation
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QGraphicsDropShadowEffect, QListView,
    QListWidget, QSplitter, QStyle, QStyledItemDelegate, QStyleOptionButton, QWidget, QPushButton,
)

from glass import apply_native_glass, clear_native_glass, decide_mode
from design import (LIGHTS, MOTION, RADIUS, SHADOW, THEME, THEME_NAME,
                    TYPE, glass_mode_for, low_performance, motion_enabled)

class SidebarSplitter(QSplitter):
    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        # Allow a resize past the sidebar breakpoint in a single step.
        if self.count() == 2:
            size.setWidth(self.widget(1).minimumSizeHint().width())
        return size


class GlassBackdrop(QWidget):
    """Liquid-glass surface: native acrylic, painted lights, or solid.

    ``tint`` is the dark-glass opacity percent painted over the backdrop
    (None keeps the surface fully clear over native acrylic). ``rounded``
    clips to a sheet radius with a bright rim, for floating panels.
    """

    def __init__(self, tint=None, rounded=False):
        super().__init__()
        self.mode = "off"
        self.tint = tint
        self.rounded = rounded
        self._background = None
        self.native_status = "not requested"
        self.setAutoFillBackground(False)

    def set_tint(self, tint):
        if tint != self.tint:
            self.tint = tint
            self.update()

    def activate(self, hwnd):
        override = os.getenv("LOCALAGENT_GLASS", "auto").strip().lower()
        forced = glass_mode_for(low_performance(), override)
        if forced == "off":
            # Solid fill; also stop DWM compositing blur behind it.
            if sys.platform == "win32":
                self.native_status = clear_native_glass(hwnd)
            self.mode = "off"
            self._background = None
        elif forced == "painted":
            self.mode = "painted"
        else:
            if sys.platform == "win32":
                self.native_status = apply_native_glass(
                    hwnd, dark=THEME_NAME == "dark")
            self.mode = decide_mode(sys.platform, override, self.native_status)
        self.update()

    def _tint_color(self):
        red, green, blue = (int(part) for part in THEME["tint_rgb"].split(","))
        return QColor(red, green, blue, round(255 * self.tint / 100))

    def paintEvent(self, event):
        with QPainter(self) as target:
            target.setRenderHint(QPainter.Antialiasing)
            path = None
            if self.rounded:
                path = QPainterPath()
                path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5),
                                    RADIUS["sheet"], RADIUS["sheet"])
                target.setClipPath(path)
            if self.mode == "off":
                self._background = None
                target.fillRect(event.rect(), QColor(THEME["window"]))
            elif self.mode == "native":
                if self.tint is not None:
                    target.fillRect(event.rect(), self._tint_color())
            else:
                ratio = self.devicePixelRatioF()
                size = self.size() * ratio
                if (self._background is None or self._background.size() != size
                        or self._background.devicePixelRatio() != ratio):
                    self._background = QPixmap(size)
                    self._background.setDevicePixelRatio(ratio)
                    self._background.fill(QColor(THEME["window"]))
                    with QPainter(self._background) as painter:
                        self._paint_lights(painter)
                target.drawPixmap(0, 0, self._background)
                if self.tint is not None:
                    # Painted lights already carry the window color; a gentler
                    # wash keeps the opacity slider visible without going flat.
                    wash = self._tint_color()
                    wash.setAlpha(round(wash.alpha() * .45))
                    target.fillRect(event.rect(), wash)
            if path is not None:
                target.setClipping(False)
                rim = QColor(THEME["rim_color"])
                rim.setAlpha(79)
                target.setPen(QPen(rim, 1))
                target.setBrush(Qt.NoBrush)
                target.drawPath(path)

    def _paint_lights(self, painter):
        for x, y, rx, ry, angle, color in LIGHTS:
            painter.save()
            painter.scale(self.width(), self.height())
            painter.translate(x, y)
            painter.rotate(angle)
            painter.scale(rx, ry)
            glow = QRadialGradient(0, 0, 1)
            glow.setColorAt(0, QColor(color))
            edge = QColor(color)
            edge.setAlpha(0)
            glow.setColorAt(1, edge)
            painter.fillRect(QRectF(-1, -1, 2, 2), glow)
            painter.restore()


def shadow(widget):
    if not motion_enabled():
        return
    blur, offset, color = SHADOW
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, offset)
    effect.setColor(QColor(*color))
    widget.setGraphicsEffect(effect)


def line_icon(path, color=THEME["text"], size=18):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{path}" stroke="{color}" stroke-width="1.8" fill="none" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pixmap = QPixmap(size * 3, size * 3)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        QSvgRenderer(svg.encode()).render(painter)
    pixmap.setDevicePixelRatio(3)
    return QIcon(pixmap)


class SmoothScrolling:
    """Pixel scrolling with a short, interruptible ease-out tail.

    Mouse-wheel notches and trackpad deltas accumulate into one target, so
    rapid input glides instead of restarting from a stale position. Direct
    manipulation (scrollbar drag, keys, touch-style pixel deltas already
    handled by Qt) always wins over the animation.
    """

    def _init_smooth_scrolling(self):
        if hasattr(self, "setVerticalScrollMode"):
            self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        bar = self.verticalScrollBar()
        self._scroll_target = bar.value()
        self._scroll_animation = QPropertyAnimation(bar, b"value", self)
        self._scroll_animation.setEasingCurve(QEasingCurve.OutQuint)
        bar.sliderPressed.connect(self._stop_smooth_scroll)
        bar.rangeChanged.connect(self._clamp_smooth_scroll)

    def _stop_smooth_scroll(self):
        self._scroll_animation.stop()
        self._scroll_target = self.verticalScrollBar().value()

    def _clamp_smooth_scroll(self, minimum, maximum):
        self._scroll_target = max(minimum, min(maximum, self._scroll_target))

    def smooth_scroll_to(self, value, duration=None):
        bar = self.verticalScrollBar()
        target = max(bar.minimum(), min(bar.maximum(), round(value)))
        self._scroll_target = target
        if not motion_enabled() or not self.isVisible() or target == bar.value():
            self._scroll_animation.stop()
            bar.setValue(target)
            return target
        distance = abs(target - bar.value())
        self._scroll_animation.stop()
        self._scroll_animation.setDuration(
            duration or max(170, min(MOTION["scroll"], 150 + distance // 2)))
        self._scroll_animation.setStartValue(bar.value())
        self._scroll_animation.setEndValue(target)
        self._scroll_animation.start()
        return target

    def wheelEvent(self, event):
        if not motion_enabled() or event.modifiers() & Qt.ControlModifier:
            return super().wheelEvent(event)
        pixel = event.pixelDelta().y()
        angle = event.angleDelta().y()
        if event.modifiers() & Qt.ShiftModifier:
            return super().wheelEvent(event)
        if pixel:
            # Trackpads already deliver a stream of small pixel deltas;
            # applying them directly preserves the OS momentum curve.
            self._stop_smooth_scroll()
            bar = self.verticalScrollBar()
            bar.setValue(max(bar.minimum(), min(bar.maximum(), bar.value() - pixel)))
            self._scroll_target = bar.value()
            event.accept()
            return
        if not angle:
            return super().wheelEvent(event)
        bar = self.verticalScrollBar()
        if self._scroll_animation.state() != QPropertyAnimation.Running:
            self._scroll_target = bar.value()
        # One notch ≈ 1.5 catalog rows; fractional/high-resolution wheels
        # scale proportionally instead of jumping a whole page.
        self.smooth_scroll_to(self._scroll_target - angle * 84 / 120)
        event.accept()

    def keyPressEvent(self, event):
        self._stop_smooth_scroll()
        super().keyPressEvent(event)
        self._scroll_target = self.verticalScrollBar().value()

    def mousePressEvent(self, event):
        self._stop_smooth_scroll()
        super().mousePressEvent(event)


class SmoothListView(SmoothScrolling, QListView):
    def __init__(self, *args):
        super().__init__(*args)
        self._init_smooth_scrolling()
        self.setUniformItemSizes(True)
        self.setSpacing(2)


class SmoothListWidget(SmoothScrolling, QListWidget):
    def __init__(self, *args):
        super().__init__(*args)
        self._init_smooth_scrolling()

    def scrollTo(self, index, hint=QAbstractItemView.EnsureVisible):
        if not index.isValid() or not motion_enabled() or not self.isVisible():
            return super().scrollTo(index, hint)
        rect = self.visualRect(index)
        if not rect.isValid():
            return super().scrollTo(index, hint)
        bar = self.verticalScrollBar()
        top = bar.value() + rect.top()
        bottom = bar.value() + rect.bottom()
        viewport = self.viewport().height()
        if hint == QAbstractItemView.PositionAtTop:
            target = top
        elif hint == QAbstractItemView.PositionAtBottom:
            target = bottom - viewport
        elif hint == QAbstractItemView.PositionAtCenter:
            target = top - (viewport - rect.height()) // 2
        elif rect.top() < 0:
            target = top
        elif rect.bottom() > viewport:
            target = bottom - viewport
        else:
            return
        self.smooth_scroll_to(target, MOTION["select"])


MODEL_CARD_ROLE = Qt.UserRole + 1


class ModelCardDelegate(QStyledItemDelegate):
    """Two-line premium model rows: name/size, capabilities, fit pill."""

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 60)

    def paint(self, painter, option, index):
        data = index.data(MODEL_CARD_ROLE)
        if not isinstance(data, dict):
            return super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect).adjusted(3, 3, -3, -3)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected:
            fill, edge = QColor(THEME["card_selected"]), QColor(THEME["card_edge_selected"])
        elif hovered:
            fill, edge = QColor(THEME["card_hover"]), QColor(THEME["card_edge_hover"])
        else:
            fill, edge = QColor(THEME["card_bg"]), QColor(THEME["card_edge"])
        painter.setBrush(fill)
        painter.setPen(QPen(edge, 1))
        painter.drawRoundedRect(rect, RADIUS["card"] - 1, RADIUS["card"] - 1)
        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(THEME["accent"]))
            painter.drawRoundedRect(QRectF(rect.left() + 7, rect.top() + 13, 3, 28), 1.5, 1.5)

        fit_colors = {"fits": THEME["success"], "tight": THEME["warning"],
                      "too_big": THEME["error"]}
        fit_color = QColor(fit_colors.get(data.get("fit_key"), THEME["muted"]))
        pill_font = QFont(option.font)
        pill_font.setPixelSize(TYPE["small"])
        pill_font.setBold(True)
        pill_text = str(data.get("fit", ""))
        pill_width = min(150, QFontMetrics(pill_font).horizontalAdvance(pill_text) + 30)
        pill = QRectF(rect.right() - pill_width - 12, rect.top() + 8, pill_width, 20)
        pill_fill = QColor(fit_color)
        pill_fill.setAlpha(34 if selected else 24)
        painter.setBrush(pill_fill)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(pill, 10, 10)
        painter.setBrush(fit_color)
        painter.drawEllipse(QRectF(pill.left() + 8, pill.center().y() - 3, 6, 6))
        painter.setFont(pill_font)
        painter.setPen(fit_color)
        painter.drawText(pill.adjusted(18, 0, -6, 0),
                         Qt.AlignVCenter | Qt.AlignLeft, pill_text)

        text_left = rect.left() + 18
        text_right = pill.left() - 12
        name_font = QFont(option.font)
        name_font.setPixelSize(TYPE["body"])
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(QColor(THEME["text"]))
        name = QFontMetrics(name_font).elidedText(
            str(data.get("tag", "")), Qt.ElideRight, max(40, int(text_right - text_left - 78)))
        painter.drawText(QRectF(text_left, rect.top() + 6, text_right - text_left, 22),
                         Qt.AlignVCenter | Qt.AlignLeft, name)
        size_font = QFont(option.font)
        size_font.setPixelSize(TYPE["small"])
        size_font.setBold(True)
        painter.setFont(size_font)
        painter.setPen(QColor(THEME["accent"] if selected else THEME["muted"]))
        painter.drawText(QRectF(text_left, rect.top() + 6, text_right - text_left, 22),
                         Qt.AlignVCenter | Qt.AlignRight, str(data.get("size", "")))

        meta_font = QFont(option.font)
        meta_font.setPixelSize(TYPE["small"])
        painter.setFont(meta_font)
        painter.setPen(QColor(THEME["muted"]))
        meta = QFontMetrics(meta_font).elidedText(
            str(data.get("meta", "")), Qt.ElideRight, max(40, int(rect.width() - 36)))
        painter.drawText(QRectF(text_left, rect.top() + 30, rect.width() - 36, 20),
                         Qt.AlignVCenter | Qt.AlignLeft, meta)
        painter.restore()


class MetricRing(QWidget):
    def __init__(self, color):
        super().__init__()
        self.setFixedSize(32, 32)
        self.color = QColor(color)
        self.percent = None

    def set_percent(self, value):
        if value != self.percent:
            self.percent = value
            self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            bounds = QRectF(2, 2, 28, 28)
            pen = painter.pen()
            pen.setWidthF(3.5)
            pen.setCapStyle(Qt.RoundCap)
            pen.setColor(QColor(THEME["track"]))
            painter.setPen(pen)
            painter.drawEllipse(bounds)
            if self.percent is not None:
                pen.setColor(self.color)
                painter.setPen(pen)
                painter.drawArc(bounds, 90 * 16, -round(57.6 * min(100, max(0, self.percent))))


class GlassComboBox(QComboBox):
    """Editable picker with pixel-smooth popup and a rotating disclosure."""

    def __init__(self, *args):
        super().__init__(*args)
        self.setMaxVisibleItems(12)
        view = SmoothListView(self)
        view.setMouseTracking(True)
        self.setView(view)
        self._arrow = 0.0
        self._arrow_animation = QVariantAnimation(self)
        self._arrow_animation.setDuration(MOTION["popup"])
        self._arrow_animation.setEasingCurve(QEasingCurve.OutCubic)
        self._arrow_animation.valueChanged.connect(self._set_arrow)
        self._popup_animation = None

    def _set_arrow(self, value):
        self._arrow = float(value)
        self.update()

    def _animate_arrow(self, value):
        self._arrow_animation.stop()
        if motion_enabled() and self.isVisible():
            self._arrow_animation.setStartValue(self._arrow)
            self._arrow_animation.setEndValue(value)
            self._arrow_animation.start()
        else:
            self._set_arrow(value)

    def showPopup(self):
        super().showPopup()
        self._animate_arrow(1.0)
        popup = self.view().window()
        if motion_enabled() and popup is not self.window():
            popup.setWindowOpacity(0.0)
            self._popup_animation = QPropertyAnimation(popup, b"windowOpacity", self)
            self._popup_animation.setDuration(MOTION["popup"])
            self._popup_animation.setStartValue(0.0)
            self._popup_animation.setEndValue(1.0)
            self._popup_animation.setEasingCurve(QEasingCurve.OutCubic)
            self._popup_animation.start()

    def hidePopup(self):
        super().hidePopup()
        self._animate_arrow(0.0)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.translate(self.width() - 17, self.height() // 2)
            painter.rotate(180 * self._arrow)
            pen = painter.pen()
            pen.setColor(QColor(THEME["muted"]))
            pen.setWidthF(1.6)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawLine(-4, -2, 0, 2)
            painter.drawLine(0, 2, 4, -2)


class GlassButton(QPushButton):
    """Short, local highlight transitions. No idle animation or layout changes."""

    def __init__(self, *args):
        super().__init__(*args)
        self.light = 0
        self.animation = None
        # Connected unconditionally: _fade consults motion_enabled()
        # live, so the low-performance switch works both ways on
        # buttons constructed before the toggle.
        self.pressed.connect(lambda: self._fade(32, "press"))
        self.released.connect(lambda: self._fade(12 if self.underMouse() else 0))

    def _highlight(self, value):
        self.light = value
        self.update()

    def _fade(self, value, timing="hover"):
        if not motion_enabled():
            if self.animation:
                self.animation.stop()
            self._highlight(0)
            return
        if self.animation is None:
            self.animation = QVariantAnimation(self)
            self.animation.valueChanged.connect(self._highlight)
        if self.animation:
            self.animation.stop()
            self.animation.setDuration(MOTION[timing])
            self.animation.setStartValue(self.light)
            self.animation.setEndValue(value)
            self.animation.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._fade(12)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._fade(0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.light and self.isEnabled():
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                overlay = QColor(THEME["overlay"])
                overlay.setAlpha(self.light)
                painter.setBrush(overlay)
                painter.drawRoundedRect(self.rect(), RADIUS["control"], RADIUS["control"])


class GlassCheckBox(QCheckBox):
    """Native checkbox semantics and keyboard behavior with a sliding thumb."""

    def __init__(self, *args):
        super().__init__(*args)
        self.slide = QVariantAnimation(self)
        self.slide.setDuration(MOTION["hover"])
        self.slide.valueChanged.connect(lambda _: self.update())
        self.toggled.connect(self._toggle)

    def _toggle(self, checked):
        self.slide.stop()
        if motion_enabled() and self.isVisible():
            self.slide.setStartValue(float(not checked))
            self.slide.setEndValue(float(checked))
            self.slide.start()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
        position = (self.slide.currentValue() if self.slide.state() == QVariantAnimation.Running
                    else float(self.isChecked()))
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setOpacity(1 if self.isEnabled() else .55)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(THEME["accent" if self.isChecked() else "border_strong"]))
            painter.drawRoundedRect(rect, 8, 8)
            painter.setBrush(QColor(THEME["ink" if self.isChecked() else "text"]))
            painter.drawEllipse(QRectF(rect.x() + 2 + 12 * position, rect.y() + 2, 12, 12))
