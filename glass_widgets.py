"""Qt surfaces and vector control icons for the desktop window."""

import os
import sys

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QRadialGradient
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGraphicsDropShadowEffect, QSplitter, QStyle, QStyleOptionButton, QWidget,
)

from glass import apply_native_glass, decide_mode


# Normalized center, radii, rotation, color. The narrower lights cross the
# broad color fields diagonally so they remain visible through the sheets.
BASE = "#121b35"
LIGHTS = (
    (0.06, 0.02, .50, .73, -25, "#216f80"),
    (0.43, 0.12, .45, .56, -20, "#304984"),
    (0.94, 0.15, .53, .48, -25, "#594298"),
    (0.83, 0.04, .44, .16, -36, "#815a99"),
    (0.12, 0.95, .47, .57, -30, "#42377c"),
    (0.11, 0.71, .42, .15, -43, "#4264b3"),
    (0.83, 1.00, .52, .52, -35, "#174e70"),
    (0.92, 0.80, .44, .18, -52, "#128691"),
    (0.56, 0.94, .42, .16, -45, "#30539c"),
)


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
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(BASE))
            if self.mode == "painted":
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
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(22)
    effect.setOffset(0, 5)
    effect.setColor(QColor(4, 8, 35, 65))
    widget.setGraphicsEffect(effect)


def line_icon(path, color="#e5efff", size=18):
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
            pen.setColor(QColor("#e0eaff"))
            pen.setWidthF(1.6)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawLine(-4, -2, 0, 2)
            painter.drawLine(0, 2, 4, -2)


class GlassCheckBox(QCheckBox):
    """Keep the checked state legible without relying on color alone."""
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            option = QStyleOptionButton()
            self.initStyleOption(option)
            rect = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.translate(rect.center())
                pen = painter.pen()
                pen.setWidth(2)
                pen.setColor(QColor("#133250"))
                pen.setCapStyle(Qt.RoundCap)
                painter.setPen(pen)
                painter.drawLine(-4, 0, -1, 3)
                painter.drawLine(-1, 3, 5, -3)
