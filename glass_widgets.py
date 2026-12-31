"""Qt surfaces and vector control icons for the desktop window."""

import os
import sys

from PySide6.QtCore import Qt, QRectF, QVariantAnimation
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QRadialGradient
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGraphicsDropShadowEffect, QSplitter, QStyle, QStyleOptionButton, QWidget, QPushButton,
)

from glass import apply_native_glass, decide_mode
from design import LIGHTS, MOTION, RADIUS, SHADOW, THEME, motion_enabled

class SidebarSplitter(QSplitter):
    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        # Allow a resize past the sidebar breakpoint in a single step.
        if self.count() == 2:
            size.setWidth(self.widget(1).minimumSizeHint().width())
        return size


class GlassBackdrop(QWidget):
    def __init__(self):
        super().__init__()
        self.mode = "off"
        self._background = None
        self.native_status = "not requested"
        self.setAutoFillBackground(False)

    def activate(self, hwnd):
        override = os.getenv("LOCALAGENT_GLASS", "auto").strip().lower()
        if override not in ("painted", "off") and sys.platform == "win32":
            self.native_status = apply_native_glass(hwnd, dark=True)
        self.mode = decide_mode(sys.platform, override, self.native_status)
        self.update()

    def paintEvent(self, event):
        if self.mode == "native":
            return
        with QPainter(self) as target:
            if self.mode == "off":
                self._background = None
                target.fillRect(event.rect(), QColor(THEME["window"]))
                return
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
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        QSvgRenderer(svg.encode()).render(painter)
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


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
            pen.setColor(QColor(255, 255, 255, 45))
            painter.setPen(pen)
            painter.drawEllipse(bounds)
            if self.percent is not None:
                pen.setColor(self.color)
                painter.setPen(pen)
                painter.drawArc(bounds, 90 * 16, -round(57.6 * min(100, max(0, self.percent))))


class GlassComboBox(QComboBox):
    """Draw a consistent disclosure arrow, including in editable pickers."""
    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.translate(self.width() - 17, self.height() // 2)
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
        if motion_enabled():
            self.animation = QVariantAnimation(self)
            self.animation.valueChanged.connect(self._highlight)
            self.pressed.connect(lambda: self._fade(32, "press"))
            self.released.connect(lambda: self._fade(12 if self.underMouse() else 0))

    def _highlight(self, value):
        self.light = value
        self.update()

    def _fade(self, value, timing="hover"):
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
                painter.setBrush(QColor(255, 255, 255, self.light))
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
