"""
SI Upscale HDR  -  by Streaming Idiot
Batch-upscale a folder of SDR video to 4K and convert it to HDR10 for YouTube
with a choice of 3D LUT looks.  UI styled after the SI VST plugin family.
"""
from __future__ import annotations

import ctypes
import json
import os
import random
import shutil
import sys
import tempfile
import time
from collections import deque

from PySide6.QtCore import (Qt, QRectF, QPointF, QSize, QTimer, QThread, Signal, QSettings,
                            QProcess, QUrl, QRect, QEventLoop)
from PySide6.QtGui import (QPainter, QColor, QLinearGradient, QRadialGradient, QPen, QBrush,
                           QFont, QFontMetrics, QFontMetricsF, QPainterPath, QPixmap, QImage, QIcon,
                           QDesktopServices, QConicalGradient, QAction, QGuiApplication)
from PySide6.QtWidgets import (QApplication, QWidget, QHBoxLayout, QVBoxLayout, QGridLayout,
                               QLabel, QPushButton, QComboBox, QFileDialog, QTableWidget,
                               QTableWidgetItem, QHeaderView, QAbstractItemView,
                               QStyledItemDelegate, QPlainTextEdit, QStackedWidget, QMessageBox,
                               QSizePolicy, QFrame, QMenu, QStyle, QAbstractButton,
                               QStyleOptionViewItem)

import engine as E
import updater as U
from silicense import LicenseManager
from silicense_qt import LicenseDialog, enforce

APP_NAME = "SI Upscale HDR"
VERSION = "v1.4"

# --------------------------------------------------------------------------
# Registration  (codes come from the SI License Manager WordPress plugin)
# --------------------------------------------------------------------------
LICENSE_PUBLIC_KEY = "/vIubaSf4s5Ub2XtUTgae/lWdjx2ADPvCinX6z5yCRg="   # from streamingidiot.com > SI Licenses > Settings & Keys
LICENSE_SERVER = "https://streamingidiot.com/"   # online revoke check, "Request a code…", "Lost your code?"
LICENSE_BUY_URL = "https://streamingidiot.com/register-your-software/"
LIC = LicenseManager("si-upscale-hdr", LICENSE_PUBLIC_KEY, vendor="StreamingIdiot",
                     server_url=LICENSE_SERVER, buy_url=LICENSE_BUY_URL,
                     buy_label="Registration page", trial_days=30,
                     tiers={1: "Standard", 2: "Pro"})

# --------------------------------------------------------------------------
# Theme  (sampled from the SI VST plugin UIs)
# --------------------------------------------------------------------------
C_BG_TOP = QColor("#24234d")
C_BG_BOT = QColor("#18173a")
C_PANEL = QColor("#2a2955")
C_PANEL2 = QColor("#23224a")
C_DISPLAY = QColor("#16152f")
C_EDGE = QColor("#45457a")
C_TEXT = QColor("#e9e9f7")
C_MUTED = QColor("#9a9ac4")
C_DIM = QColor("#6a6a98")
C_CYAN = QColor("#4fd6f2")
C_CYAN2 = QColor("#2fb4e6")
C_BLUE = QColor("#6c8cff")
C_PURPLE = QColor("#a777ff")
C_PINK = QColor("#ee6cc8")
C_GREEN = QColor("#6ee08a")
C_LIME = QColor("#b5ea4f")
C_ORANGE = QColor("#ff9a4a")
C_RED = QColor("#ff5d6c")
C_GOLD = QColor("#ffd257")

FONT = "Segoe UI"


def font(size: float, weight=QFont.Weight.Normal, spacing: float = 0.0) -> QFont:
    f = QFont(FONT)
    f.setPointSizeF(size)
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def rgba(c: QColor, a: int) -> QColor:
    c = QColor(c)
    c.setAlpha(a)
    return c


def paint_logo(p: QPainter, r: QRectF):
    """SI-style app badge: speed lines + gradient tile + 4K/HDR glyph."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = r.width()
    # speed lines
    p.setPen(QPen(rgba(C_CYAN, 170), max(1.5, s * 0.05), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i, (x0, y) in enumerate(((0.00, 0.30), (0.06, 0.46), (0.02, 0.62))):
        p.drawLine(QPointF(r.x() + s * x0, r.y() + s * y), QPointF(r.x() + s * 0.26, r.y() + s * y))
    tile = QRectF(r.x() + s * 0.20, r.y() + s * 0.08, s * 0.78, s * 0.78)
    p.translate(tile.center())
    p.rotate(-6)
    p.translate(-tile.center())
    g = QLinearGradient(tile.topLeft(), tile.bottomRight())
    g.setColorAt(0, QColor("#5ee3ff"))
    g.setColorAt(0.55, QColor("#5b7cff"))
    g.setColorAt(1, QColor("#9a5cff"))
    glow = QRadialGradient(tile.center(), s * 0.6)
    glow.setColorAt(0, rgba(C_BLUE, 90))
    glow.setColorAt(1, rgba(C_BLUE, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(glow)
    p.drawEllipse(tile.center(), s * 0.6, s * 0.6)
    p.setBrush(g)
    p.drawRoundedRect(tile, s * 0.2, s * 0.2)
    hl = QLinearGradient(tile.topLeft(), tile.center())
    hl.setColorAt(0, QColor(255, 255, 255, 90))
    hl.setColorAt(1, QColor(255, 255, 255, 0))
    p.setBrush(hl)
    p.drawRoundedRect(tile, s * 0.2, s * 0.2)
    # glyph: up-arrow + sun rays (upscale + HDR)
    c = tile.center()
    pen = QPen(QColor("white"), max(1.6, s * 0.075), Qt.PenStyle.SolidLine,
               Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    a = s * 0.17
    path = QPainterPath()
    path.moveTo(c.x() - a, c.y() + a * 0.2)
    path.lineTo(c.x(), c.y() - a * 0.95)
    path.lineTo(c.x() + a, c.y() + a * 0.2)
    p.drawPath(path)
    p.drawLine(QPointF(c.x(), c.y() - a * 0.8), QPointF(c.x(), c.y() + a * 1.15))
    pen.setWidthF(max(1.2, s * 0.045))
    p.setPen(pen)
    for dx in (-1.55, 1.55):
        p.drawLine(QPointF(c.x() + a * dx, c.y() + a * 0.95), QPointF(c.x() + a * dx * 0.8, c.y() + a * 0.95))
    p.restore()


def make_icon() -> QIcon:
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(sz, sz)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        paint_logo(p, QRectF(0, 0, sz, sz))
        p.end()
        icon.addPixmap(pm)
    return icon


# --------------------------------------------------------------------------
# Controls
# --------------------------------------------------------------------------
class Knob(QWidget):
    valueChanged = Signal(float)

    def __init__(self, label, vmin, vmax, value, step=1.0, fmt=None, big=False,
                 accent=C_CYAN, tip="", parent=None):
        super().__init__(parent)
        self.label, self.vmin, self.vmax, self.step = label, vmin, vmax, step
        self._value = value
        self.default = value
        self.fmt = fmt or (lambda v: f"{v:g}")
        self.big = big
        self.accent = accent
        self._drag = None
        d = 86 if big else 64
        self.setFixedSize(d + 44, d + (52 if big else 46))
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip(tip + ("\n" if tip else "") + "Drag up/down, scroll, double-click to reset.")

    def value(self):
        return self._value

    def setValue(self, v, emit=True):
        v = max(self.vmin, min(self.vmax, round(v / self.step) * self.step))
        if abs(v - self._value) > 1e-9:
            self._value = v
            self.update()
            if emit:
                self.valueChanged.emit(v)

    def mousePressEvent(self, e):
        self._drag = (e.position().y(), self._value)

    def mouseMoveEvent(self, e):
        if self._drag:
            dy = self._drag[0] - e.position().y()
            fine = 0.25 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
            self.setValue(self._drag[1] + dy / 160.0 * (self.vmax - self.vmin) * fine)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def mouseDoubleClickEvent(self, e):
        self.setValue(self.default)

    def wheelEvent(self, e):
        self.setValue(self._value + (self.step if e.angleDelta().y() > 0 else -self.step))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        d = 86 if self.big else 64
        cx = self.width() / 2
        cy = d / 2 + 6
        frac = (self._value - self.vmin) / (self.vmax - self.vmin or 1)
        R = d / 2
        arc = QRectF(cx - R, cy - R, 2 * R, 2 * R)
        on = self.isEnabled()
        # track
        p.setPen(QPen(QColor(10, 10, 30, 160), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(arc, 225 * 16, -270 * 16)
        # value arc (glow + core)
        acc = self.accent if on else C_DIM
        if frac > 0.001:
            p.setPen(QPen(rgba(acc, 60), 9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc, 225 * 16, int(-270 * 16 * frac))
            grad = QConicalGradient(QPointF(cx, cy), 225)
            grad.setColorAt(0.0, acc.lighter(130))
            grad.setColorAt(0.75, acc)
            p.setPen(QPen(QBrush(acc.lighter(115)), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc, 225 * 16, int(-270 * 16 * frac))
        # body
        br = R * 0.74
        sh = QRadialGradient(QPointF(cx, cy + 4), br * 1.25)
        sh.setColorAt(0.7, QColor(0, 0, 0, 120))
        sh.setColorAt(1, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sh)
        p.drawEllipse(QPointF(cx, cy + 4), br * 1.25, br * 1.25)
        body = QLinearGradient(cx, cy - br, cx, cy + br)
        body.setColorAt(0, QColor("#4a4a7c"))
        body.setColorAt(1, QColor("#1f1e40"))
        p.setBrush(body)
        p.setPen(QPen(QColor("#5c5c92"), 1))
        p.drawEllipse(QPointF(cx, cy), br, br)
        # inner glowing ring
        ir = br * 0.72
        p.setPen(QPen(rgba(acc, 220 if on else 90), 2.2))
        inner = QRadialGradient(QPointF(cx, cy - ir * 0.3), ir * 1.3)
        inner.setColorAt(0, QColor("#3b3b6a"))
        inner.setColorAt(1, QColor("#16152e"))
        p.setBrush(inner)
        p.drawEllipse(QPointF(cx, cy), ir, ir)
        # pointer
        import math
        ang = math.radians(225 - 270 * frac)
        x1, y1 = cx + math.cos(ang) * ir * 0.25, cy - math.sin(ang) * ir * 0.25
        x2, y2 = cx + math.cos(ang) * ir * 0.85, cy - math.sin(ang) * ir * 0.85
        p.setPen(QPen(QColor("white") if on else C_DIM, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        # labels
        p.setPen(C_TEXT if on else C_DIM)
        p.setFont(font(10.5 if self.big else 9, QFont.Weight.DemiBold))
        ly = cy + R + 6
        p.drawText(QRectF(0, ly, self.width(), 20), Qt.AlignmentFlag.AlignHCenter, self.label)
        p.setPen(C_MUTED if on else C_DIM)
        p.setFont(font(8.5))
        p.drawText(QRectF(0, ly + 19, self.width(), 18), Qt.AlignmentFlag.AlignHCenter, self.fmt(self._value))


class Toggle(QAbstractButton):
    def __init__(self, text="", checked=False, tip="", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setText(text)
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        fm = QFontMetrics(font(9.5, QFont.Weight.Medium))
        self.setFixedHeight(26)
        self.setMinimumWidth(48 + (fm.horizontalAdvance(text) + 10 if text else 0))
        self.toggled.connect(self.update)

    def sizeHint(self):
        return QSize(self.minimumWidth(), 26)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tr = QRectF(1, 3, 40, 20)
        on = self.isChecked()
        en = self.isEnabled()
        if on:
            g = QLinearGradient(tr.topLeft(), tr.bottomRight())
            g.setColorAt(0, C_CYAN if en else C_DIM)
            g.setColorAt(1, C_CYAN2 if en else C_DIM)
            p.setBrush(g)
            p.setPen(QPen(rgba(C_CYAN, 120), 1))
        else:
            p.setBrush(QColor("#15142c"))
            p.setPen(QPen(C_EDGE, 1))
        p.drawRoundedRect(tr, 10, 10)
        kx = tr.right() - 18 if on else tr.left() + 2
        knob = QRectF(kx, tr.top() + 2, 16, 16)
        kg = QLinearGradient(knob.topLeft(), knob.bottomLeft())
        kg.setColorAt(0, QColor("#f4f4ff"))
        kg.setColorAt(1, QColor("#b8b8d8"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(kg)
        p.drawEllipse(knob)
        p.setPen(QPen(QColor(90, 90, 130), 1))
        for dx in (-2.5, 0, 2.5):
            p.drawLine(QPointF(knob.center().x() + dx, knob.top() + 5), QPointF(knob.center().x() + dx, knob.bottom() - 5))
        if self.text():
            p.setPen(C_TEXT if en else C_DIM)
            p.setFont(font(9.5, QFont.Weight.Medium))
            p.drawText(QRectF(50, 0, self.width() - 50, self.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


class Segmented(QWidget):
    changed = Signal(str)

    def __init__(self, options, current=None, small=False, tips=None, parent=None):
        super().__init__(parent)
        self.options = list(options)
        self.current = current or self.options[0]
        self.disabled: set[str] = set()
        self.tips = tips or {}
        self.small = small
        self._f = font(8.5 if small else 9.5, QFont.Weight.DemiBold)
        fm = QFontMetrics(self._f)
        self._w = [fm.horizontalAdvance(o) + (20 if small else 28) for o in self.options]
        self.setFixedHeight(24 if small else 30)
        self.setMinimumWidth(sum(self._w) + 6)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

    def sizeHint(self):
        return QSize(sum(self._w) + 6, self.height())

    def set_current(self, v, emit=False):
        if v in self.options and v != self.current:
            self.current = v
            self.update()
            if emit:
                self.changed.emit(v)

    def set_disabled(self, opts):
        self.disabled = set(opts)
        self.update()

    def _rects(self):
        total = sum(self._w)
        scale = (self.width() - 6) / total
        x = 3.0
        out = []
        for w in self._w:
            out.append(QRectF(x, 3, w * scale, self.height() - 6))
            x += w * scale
        return out

    def mouseMoveEvent(self, e):
        for o, r in zip(self.options, self._rects()):
            if r.contains(e.position()):
                tip = self.tips.get(o, "")
                if o in self.disabled:
                    tip = (tip + "\n" if tip else "") + "Not available with your FFmpeg / GPU."
                self.setToolTip(tip)

    def mousePressEvent(self, e):
        if not self.isEnabled():
            return
        for o, r in zip(self.options, self._rects()):
            if r.contains(e.position()) and o not in self.disabled:
                if o != self.current:
                    self.current = o
                    self.update()
                    self.changed.emit(o)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        p.setPen(QPen(QColor("#33335f"), 1))
        p.setBrush(QColor("#17162f"))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, h - 1), h / 2, h / 2)
        p.setFont(self._f)
        for o, r in zip(self.options, self._rects()):
            if o == self.current:
                g = QLinearGradient(r.topLeft(), r.bottomLeft())
                g.setColorAt(0, QColor("#6ee4fa") if self.isEnabled() else C_DIM)
                g.setColorAt(1, C_CYAN2 if self.isEnabled() else C_DIM)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(rgba(C_CYAN, 50))
                p.drawRoundedRect(r.adjusted(-1, -1, 1, 2), r.height() / 2, r.height() / 2)
                p.setBrush(g)
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
                p.setPen(QColor("#0d1b33"))
            elif o in self.disabled:
                p.setPen(QColor("#4a4a72"))
            else:
                p.setPen(C_MUTED)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, o)


class Pill(QPushButton):
    STYLES = {
        "cyan": ("#72e6fb", "#2fb4e6", "#0c1a30"),
        "lime": ("#c9f25e", "#86d33a", "#132209"),
        "purple": ("#8d7bff", "#6a55e6", "#ffffff"),
        "ghost": ("#34336a", "#2a2958", "#dcdcf5"),
        "red": ("#ff7d8a", "#e0485a", "#2a0710"),
    }

    def __init__(self, text, style="cyan", h=32, bold=True, spacing=0.0, size=10.0, parent=None):
        super().__init__(text, parent)
        self.style_name = style
        self.setFixedHeight(h)
        self._f = font(size, QFont.Weight.Bold if bold else QFont.Weight.DemiBold, spacing)
        fm = QFontMetrics(self._f)
        self.setMinimumWidth(fm.horizontalAdvance(text) + 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover = False

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def set_style(self, s):
        self.style_name = s
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        top, bot, fg = self.STYLES[self.style_name]
        r = QRectF(3, 3, self.width() - 6, self.height() - 7)
        en = self.isEnabled()
        if en and self.style_name != "ghost":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(rgba(QColor(bot), 70 if self._hover else 45))
            p.drawRoundedRect(r.adjusted(-3, -2, 3, 4), r.height() / 2 + 3, r.height() / 2 + 3)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor(top).lighter(108 if self._hover else 100) if en else QColor("#3a3a5e"))
        g.setColorAt(1, QColor(bot) if en else QColor("#2e2e4e"))
        p.setBrush(g)
        p.setPen(QPen(QColor(255, 255, 255, 40 if en else 10), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        if self.isDown():
            p.setBrush(QColor(0, 0, 0, 40))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QColor(fg) if en else C_DIM)
        p.setFont(self._f)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())


class LinkButton(QPushButton):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)
        self.setStyleSheet(f"QPushButton{{color:{C_CYAN.name()};border:none;border-bottom:1px solid "
                           f"{rgba(C_CYAN, 110).name(QColor.NameFormat.HexArgb)};padding:0 0 1px 0;"
                           f"font: 600 9pt '{FONT}';background:transparent}}"
                           f"QPushButton:hover{{color:#9ff0ff}}"
                           f"QPushButton:disabled{{color:{C_DIM.name()};border-bottom-color:transparent}}")


class SICombo(QComboBox):
    """Rounded combo with a small caption and a cyan chevron, like the SI preset box."""

    def __init__(self, caption="", parent=None):
        super().__init__(parent)
        self.caption = caption
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            f"QComboBox QAbstractItemView{{background:#1c1b3d;color:{C_TEXT.name()};"
            f"selection-background-color:#2f6f9a;border:1px solid {C_EDGE.name()};outline:0;"
            f"font: 9.5pt '{FONT}';padding:4px}}"
            f"QComboBox QAbstractItemView::item{{min-height:26px;padding-left:8px}}")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor("#1b1a3b"))
        g.setColorAt(1, QColor("#22214a"))
        p.setBrush(g)
        p.setPen(QPen(QColor("#3c3b70") if self.isEnabled() else QColor("#2c2b50"), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        x = 16
        if self.caption:
            p.setPen(C_MUTED)
            p.setFont(font(8))
            fm = QFontMetrics(font(8))
            p.drawText(QRectF(x, 0, 100, self.height()), Qt.AlignmentFlag.AlignVCenter, self.caption)
            x += fm.horizontalAdvance(self.caption) + 18
        p.setPen(C_TEXT if self.isEnabled() else C_DIM)
        p.setFont(font(9.5, QFont.Weight.Medium))
        fm = QFontMetrics(font(9.5, QFont.Weight.Medium))
        txt = fm.elidedText(self.currentText(), Qt.TextElideMode.ElideRight, int(self.width() - x - 40))
        p.drawText(QRectF(x, 0, self.width() - x - 36, self.height()), Qt.AlignmentFlag.AlignVCenter, txt)
        cx, cy = self.width() - 22, self.height() / 2
        p.setPen(QPen(C_CYAN if self.isEnabled() else C_DIM, 2, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath()
        path.moveTo(cx - 5, cy - 2.5)
        path.lineTo(cx, cy + 2.5)
        path.lineTo(cx + 5, cy - 2.5)
        p.drawPath(path)


class PathField(QWidget):
    clicked = Signal()

    def __init__(self, placeholder, parent=None):
        super().__init__(parent)
        self.path = ""
        self.placeholder = placeholder
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_path(self, p):
        self.path = p
        self.setToolTip(p)
        self.update()

    def mousePressEvent(self, e):
        self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setBrush(QColor("#1a1938"))
        p.setPen(QPen(QColor("#3c3b70"), 1))
        p.drawRoundedRect(r, 9, 9)
        # folder glyph
        p.setPen(QPen(C_CYAN, 1.5))
        p.setBrush(rgba(C_CYAN, 40))
        fr = QRectF(12, self.height() / 2 - 6, 16, 12)
        path = QPainterPath()
        path.moveTo(fr.left(), fr.bottom())
        path.lineTo(fr.left(), fr.top())
        path.lineTo(fr.left() + 6, fr.top())
        path.lineTo(fr.left() + 8, fr.top() + 2)
        path.lineTo(fr.right(), fr.top() + 2)
        path.lineTo(fr.right(), fr.bottom())
        path.closeSubpath()
        p.drawPath(path)
        f = font(9.5, QFont.Weight.Medium)
        p.setFont(f)
        fm = QFontMetrics(f)
        if self.path:
            p.setPen(C_TEXT)
            txt = fm.elidedText(self.path, Qt.TextElideMode.ElideMiddle, self.width() - 48)
        else:
            p.setPen(C_DIM)
            txt = self.placeholder
        p.drawText(QRectF(38, 0, self.width() - 44, self.height()), Qt.AlignmentFlag.AlignVCenter, txt)


# --------------------------------------------------------------------------
# Panels
# --------------------------------------------------------------------------
def _rivet(p: QPainter, x, y):
    p.setPen(QPen(QColor(0, 0, 0, 90), 1))
    g = QRadialGradient(QPointF(x - 1, y - 1), 4)
    g.setColorAt(0, QColor("#8a8ab8"))
    g.setColorAt(1, QColor("#3d3d68"))
    p.setBrush(g)
    p.drawEllipse(QPointF(x, y), 3, 3)


class Card(QFrame):
    """Numbered step card (Room EQ style)."""

    def __init__(self, number, title, parent=None):
        super().__init__(parent)
        self.number, self.title = number, title
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(18, 48, 18, 14)
        self.body.setSpacing(9)
        self.header_right = QHBoxLayout()
        self.header_right.setContentsMargins(0, 0, 0, 0)
        hr = QWidget(self)
        hr.setLayout(self.header_right)
        hr.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._hr = hr
        self.active = False

    def resizeEvent(self, e):
        w = self._hr.sizeHint().width()
        self._hr.setGeometry(self.width() - w - 18, 12, w, 26)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor("#33326a"))
        g.setColorAt(1, QColor("#26254f"))
        p.setPen(QPen(QColor("#4b4a85"), 1.2))
        p.setBrush(g)
        p.drawRoundedRect(r, 14, 14)
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(1.5, 1.5, -1.5, -1.5), 13, 13)
        for x, y in ((9, 9), (r.right() - 8, 9), (9, r.bottom() - 8), (r.right() - 8, r.bottom() - 8)):
            _rivet(p, x, y)
        # badge
        bc = QPointF(30, 25)
        bg = QLinearGradient(bc.x(), bc.y() - 11, bc.x(), bc.y() + 11)
        col = C_GREEN if self.active else QColor("#55d28a")
        bg.setColorAt(0, col.lighter(115))
        bg.setColorAt(1, col.darker(115))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(rgba(col, 60))
        p.drawEllipse(bc, 14, 14)
        p.setBrush(bg)
        p.drawEllipse(bc, 11, 11)
        p.setPen(QColor("#0b2615"))
        p.setFont(font(9, QFont.Weight.Bold))
        p.drawText(QRectF(bc.x() - 11, bc.y() - 11, 22, 22), Qt.AlignmentFlag.AlignCenter, str(self.number))
        p.setPen(C_TEXT)
        p.setFont(font(11.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(50, 12, self.width() - 60, 26), Qt.AlignmentFlag.AlignVCenter, self.title)


class Display(QFrame):
    """Dark inset 'screen' with the bright bevelled rim of the SI analyzers."""

    def __init__(self, parent=None, margins=(16, 14, 16, 14)):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(8)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        rim = QLinearGradient(r.topLeft(), r.bottomRight())
        rim.setColorAt(0, QColor("#b9b9e6"))
        rim.setColorAt(0.5, QColor("#6d6da6"))
        rim.setColorAt(1, QColor("#a6a6da"))
        p.setPen(QPen(QBrush(rim), 2))
        p.setBrush(QColor("#2c2b58"))
        p.drawRoundedRect(r, 16, 16)
        inner = r.adjusted(6, 6, -6, -6)
        g = QLinearGradient(inner.topLeft(), inner.bottomLeft())
        g.setColorAt(0, QColor("#1c1b3a"))
        g.setColorAt(1, QColor("#14132b"))
        p.setPen(QPen(QColor(0, 0, 0, 160), 1.5))
        p.setBrush(g)
        p.drawRoundedRect(inner, 11, 11)
        # diagonal sheen
        path = QPainterPath()
        path.addRoundedRect(inner, 11, 11)
        p.setClipPath(path)
        sheen = QLinearGradient(inner.topLeft(), inner.bottomRight())
        sheen.setColorAt(0.30, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.36, QColor(255, 255, 255, 9))
        sheen.setColorAt(0.46, QColor(255, 255, 255, 9))
        sheen.setColorAt(0.52, QColor(255, 255, 255, 0))
        p.fillRect(inner, sheen)


class Readout(QWidget):
    def __init__(self, caption, value="--", color=C_TEXT, big=22, parent=None):
        super().__init__(parent)
        self.caption, self.value, self.color, self.big = caption, value, color, big
        self.setMinimumHeight(int(big * 1.6 + 20))
        self.setMinimumWidth(120)

    def set(self, v, color=None, caption=None):
        self.value = v
        if caption is not None:
            self.caption = caption
        if color is not None:
            self.color = color
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(C_MUTED)
        p.setFont(font(8.5))
        p.drawText(QRectF(0, 0, self.width(), 16), Qt.AlignmentFlag.AlignLeft, self.caption)
        f = font(self.big * 0.75, QFont.Weight.DemiBold)
        p.setFont(f)
        fm = QFontMetrics(f)
        txt = fm.elidedText(self.value, Qt.TextElideMode.ElideMiddle, self.width())
        p.setPen(self.color)
        p.drawText(QRectF(0, 16, self.width(), self.height() - 16),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, txt)


class Caption(QLabel):
    def __init__(self, text, size=8.5, color=C_MUTED, weight=QFont.Weight.Normal, parent=None):
        super().__init__(text, parent)
        self.setFont(font(size, weight))
        self.setStyleSheet(f"color:{color.name()};background:transparent")


# --------------------------------------------------------------------------
# Visualisations
# --------------------------------------------------------------------------
class SpeedGraph(QWidget):
    """Live encode-speed trace, drawn like the SI Limiter history view."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.samples = deque(maxlen=300)
        self.target_fps = 0.0
        self.setMinimumHeight(120)

    def reset(self, target_fps=0.0):
        self.samples.clear()
        self.target_fps = target_fps
        self.update()

    def push(self, fps):
        self.samples.append(fps)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(36, 18, self.width() - 44, self.height() - 26)
        p.setPen(C_MUTED)
        p.setFont(font(8))
        p.drawText(QRectF(0, 0, 300, 14), Qt.AlignmentFlag.AlignLeft, "Encode speed  ·  frames per second")
        p.fillRect(r, QColor(255, 255, 255, 6))
        top = max([self.target_fps * 1.25] + list(self.samples) + [10.0])
        nice = [10, 20, 30, 60, 90, 120, 180, 240, 360, 480, 600, 900, 1200]
        top = next((n for n in nice if n >= top), top)
        p.setFont(font(7.5))
        for i in range(5):
            y = r.top() + r.height() * i / 4
            p.setPen(QPen(QColor(255, 255, 255, 14), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(C_DIM)
            p.drawText(QRectF(0, y - 7, 30, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{top * (1 - i / 4):.0f}")
        if self.target_fps:
            y = r.bottom() - r.height() * self.target_fps / top
            p.setPen(QPen(QColor(255, 255, 255, 150), 1.2))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setFont(font(7.5, QFont.Weight.DemiBold))
            p.setPen(QColor(255, 255, 255, 200))
            p.drawText(QRectF(r.right() - 150, y - 15, 148, 13), Qt.AlignmentFlag.AlignRight,
                       f"Real time  {self.target_fps:.0f} fps")
        if len(self.samples) < 2:
            p.setPen(C_DIM)
            p.setFont(font(9))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Idle — start the queue to see live speed")
            return
        n = self.samples.maxlen
        pts = []
        for i, v in enumerate(self.samples):
            x = r.right() - (len(self.samples) - 1 - i) * r.width() / (n - 1)
            pts.append(QPointF(x, r.bottom() - r.height() * min(v, top) / top))
        path = QPainterPath(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        fill = QPainterPath(path)
        fill.lineTo(pts[-1].x(), r.bottom())
        fill.lineTo(pts[0].x(), r.bottom())
        fill.closeSubpath()
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0, rgba(C_BLUE, 90))
        g.setColorAt(1, rgba(C_BLUE, 5))
        p.fillPath(fill, g)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rgba(C_BLUE, 70), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        p.setPen(QPen(QColor("#9fb4ff"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)


class LutCurve(QWidget):
    """SDR input level -> HDR output nits for every LUT, on a PQ (perceptual) axis."""
    TICKS = [0.1, 1, 10, 100, 203, 400, 1000, 4000, 10000]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.luts: list[E.LutInfo] = []
        self.current: E.LutInfo | None = None
        self.hover_x = None
        self.setMouseTracking(True)
        self.setMinimumHeight(220)

    def set_luts(self, luts, current):
        self.luts, self.current = luts, current
        self.update()

    def _plot(self):
        return QRectF(52, 44, self.width() - 66, self.height() - 76)

    def mouseMoveEvent(self, e):
        r = self._plot()
        self.hover_x = (e.position().x() - r.left()) / r.width() if r.contains(e.position()) else None
        self.update()

    def leaveEvent(self, e):
        self.hover_x = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._plot()
        maxpq = E.nits_to_pq(4000)
        minpq = E.nits_to_pq(0.05)

        def y_of(n):
            v = (E.nits_to_pq(max(n, 0.05)) - minpq) / (maxpq - minpq)
            return r.bottom() - r.height() * max(0.0, min(1.0, v))

        # legend
        p.setFont(font(8.5, QFont.Weight.Medium))
        lx = r.left()
        for col, txt, dash in ((C_CYAN, "Selected look", False), (QColor(180, 180, 220, 120), "Other looks", False),
                               (C_GOLD, "SDR (100-nit 2.4 gamma)", True)):
            pen = QPen(col, 2.5)
            if dash:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(lx, 16), QPointF(lx + 16, 16))
            p.setPen(C_MUTED)
            fm = QFontMetrics(p.font())
            p.drawText(QPointF(lx + 22, 20), txt)
            lx += fm.horizontalAdvance(txt) + 42
        # grid
        p.setFont(font(7.5))
        for n in self.TICKS:
            if n > 4000:
                continue
            y = y_of(n)
            p.setPen(QPen(QColor(255, 255, 255, 30 if n in (100, 1000) else 14), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(C_GOLD if n == 203 else C_DIM)
            p.drawText(QRectF(0, y - 7, r.left() - 6, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{n:g}")
        for i in range(0, 11):
            x = r.left() + r.width() * i / 10
            p.setPen(QPen(QColor(255, 255, 255, 12), 1))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            if i % 2 == 0:
                p.setPen(C_DIM)
                p.drawText(QRectF(x - 20, r.bottom() + 4, 40, 14), Qt.AlignmentFlag.AlignHCenter, f"{i * 10}%")
        p.setPen(C_MUTED)
        p.drawText(QRectF(r.left(), r.bottom() + 16, r.width(), 14), Qt.AlignmentFlag.AlignHCenter,
                   "SDR input level (IRE)")
        p.save()
        p.translate(12, r.center().y())
        p.rotate(-90)
        p.drawText(QRectF(-60, -8, 120, 14), Qt.AlignmentFlag.AlignCenter, "HDR output (nits)")
        p.restore()

        def curve_path(fn, steps=120):
            path = QPainterPath()
            for i in range(steps + 1):
                x = i / steps
                pt = QPointF(r.left() + r.width() * x, y_of(fn(x)))
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            return path

        # SDR reference
        pen = QPen(C_GOLD, 1.6, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawPath(curve_path(lambda x: 100 * x ** 2.4))
        for l in self.luts:
            if l is self.current or not l.curve:
                continue
            p.setPen(QPen(QColor(180, 180, 220, 70), 1.4))
            p.drawPath(curve_path(l.nits_at))
        cur = self.current
        if cur and cur.curve:
            path = curve_path(cur.nits_at)
            fill = QPainterPath(path)
            fill.lineTo(r.right(), r.bottom())
            fill.lineTo(r.left(), r.bottom())
            fill.closeSubpath()
            g = QLinearGradient(0, r.top(), 0, r.bottom())
            g.setColorAt(0, rgba(C_CYAN, 70))
            g.setColorAt(1, rgba(C_PURPLE, 8))
            p.fillPath(fill, g)
            p.setPen(QPen(rgba(C_CYAN, 70), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
            p.setPen(QPen(QColor("#8be9ff"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
            # readouts
            p.setFont(font(9, QFont.Weight.DemiBold))
            p.setPen(C_ORANGE)
            txt = (f"{cur.name}:  peak {cur.peak_nits:.0f} nits  ·  75% → {cur.nits_at(0.75):.0f}  ·  "
                   f"50% → {cur.nits_at(0.5):.0f}  ·  black {cur.nits_at(0):.3f}")
            p.drawText(QRectF(r.left(), r.top() + 4, r.width() - 8, 16), Qt.AlignmentFlag.AlignRight, txt)
            if self.hover_x is not None:
                x = max(0.0, min(1.0, self.hover_x))
                px = r.left() + r.width() * x
                n = cur.nits_at(x)
                p.setPen(QPen(QColor(255, 255, 255, 90), 1, Qt.PenStyle.DotLine))
                p.drawLine(QPointF(px, r.top()), QPointF(px, r.bottom()))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("white"))
                p.drawEllipse(QPointF(px, y_of(n)), 4, 4)
                p.setPen(C_TEXT)
                p.setFont(font(8.5, QFont.Weight.DemiBold))
                tx = px + 8 if px < r.right() - 160 else px - 158
                p.drawText(QRectF(tx, y_of(n) - 26, 150, 16), Qt.AlignmentFlag.AlignLeft,
                           f"{x * 100:.0f}% IRE → {n:.1f} nits")
        elif cur and cur.error:
            p.setPen(C_RED)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, cur.error)


class PreviewView(QWidget):
    """Before/after split with a draggable divider."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.before: QPixmap | None = None
        self.after: QPixmap | None = None
        self.split = 0.5
        self.message = "Select a file in the queue to preview it"
        self.after_label = "AFTER"
        self.info = ""
        self.setMinimumHeight(220)
        self.setCursor(Qt.CursorShape.SplitHCursor)

    def set_images(self, before, after, after_label, info):
        self.before, self.after = before, after
        self.after_label, self.info = after_label, info
        self.message = ""
        self.update()

    def set_message(self, m):
        self.message = m
        self.update()

    def _img_rect(self):
        pm = self.before or self.after
        area = QRectF(0, 0, self.width(), self.height() - 22)
        if not pm:
            return area
        s = min(area.width() / pm.width(), area.height() / pm.height())
        w, h = pm.width() * s, pm.height() * s
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)

    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            r = self._img_rect()
            self.split = max(0.0, min(1.0, (e.position().x() - r.left()) / max(1, r.width())))
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = self._img_rect()
        clip = QPainterPath()
        clip.addRoundedRect(r, 8, 8)
        p.fillPath(clip, QColor(0, 0, 0, 90))
        if self.before:
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(r.toRect(), self.before)
            if self.after:
                sx = r.left() + r.width() * self.split
                p.setClipRect(QRectF(sx, r.top(), r.right() - sx, r.height()))
                p.drawPixmap(r.toRect(), self.after)
            p.restore()
            if self.after:
                sx = r.left() + r.width() * self.split
                p.setPen(QPen(rgba(C_CYAN, 90), 6))
                p.drawLine(QPointF(sx, r.top()), QPointF(sx, r.bottom()))
                p.setPen(QPen(QColor("white"), 2))
                p.drawLine(QPointF(sx, r.top()), QPointF(sx, r.bottom()))
                p.setBrush(C_CYAN)
                p.setPen(QPen(QColor("white"), 2))
                p.drawEllipse(QPointF(sx, r.center().y()), 10, 10)
                p.setPen(QPen(QColor("#0c1a30"), 2))
                cy = r.center().y()
                p.drawLine(QPointF(sx - 4, cy), QPointF(sx - 1, cy - 3))
                p.drawLine(QPointF(sx - 4, cy), QPointF(sx - 1, cy + 3))
                p.drawLine(QPointF(sx + 4, cy), QPointF(sx + 1, cy - 3))
                p.drawLine(QPointF(sx + 4, cy), QPointF(sx + 1, cy + 3))
            for txt, left, col in (("BEFORE  ·  SDR", True, C_TEXT), (self.after_label, False, C_CYAN)):
                if not left and not self.after:
                    continue
                f = font(8, QFont.Weight.Bold, 1.2)
                fm = QFontMetrics(f)
                w = fm.horizontalAdvance(txt) + 18
                br = QRectF(r.left() + 10 if left else r.right() - w - 10, r.top() + 10, w, 20)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(10, 10, 30, 190))
                p.drawRoundedRect(br, 10, 10)
                p.setPen(col)
                p.setFont(f)
                p.drawText(br, Qt.AlignmentFlag.AlignCenter, txt)
        if self.message:
            p.setPen(C_MUTED)
            p.setFont(font(9.5))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
        p.setPen(C_DIM)
        p.setFont(font(8))
        p.drawText(QRectF(0, self.height() - 18, self.width(), 16), Qt.AlignmentFlag.AlignCenter, self.info)


class ProgressDelegate(QStyledItemDelegate):
    COLORS = {"done": C_GREEN, "fail": C_RED, "run": C_CYAN, "skip": C_GOLD, "wait": C_DIM, "hdr": C_ORANGE}

    def paint(self, p: QPainter, opt: QStyleOptionViewItem, idx):
        data = idx.data(Qt.ItemDataRole.UserRole) or {}
        state = data.get("state", "wait")
        pct = data.get("pct", 0.0)
        text = idx.data(Qt.ItemDataRole.DisplayRole) or ""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if opt.state & QStyle.StateFlag.State_Selected:
            p.fillRect(opt.rect, QColor(79, 214, 242, 28))
        r = QRectF(opt.rect).adjusted(6, 7, -8, -7)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 14))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        col = self.COLORS.get(state, C_DIM)
        frac = 1.0 if state in ("done", "fail", "skip") else pct
        if frac > 0:
            fr = QRectF(r.left(), r.top(), max(r.height(), r.width() * frac), r.height())
            g = QLinearGradient(fr.topLeft(), fr.topRight())
            if state == "run":
                g.setColorAt(0, C_BLUE)
                g.setColorAt(1, C_CYAN)
            else:
                g.setColorAt(0, rgba(col, 90))
                g.setColorAt(1, rgba(col, 140))
            p.setBrush(g)
            p.drawRoundedRect(fr, r.height() / 2, r.height() / 2)
        p.setPen(QColor("#0c1a30") if state == "run" and pct > 0.55 else (col.lighter(120) if state != "wait" else C_MUTED))
        p.setFont(font(8, QFont.Weight.DemiBold))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()


# --------------------------------------------------------------------------
# Background workers
# --------------------------------------------------------------------------
class CapWorker(QThread):
    done = Signal(object)

    def __init__(self, ffmpeg):
        super().__init__()
        self.ffmpeg = ffmpeg

    def run(self):
        self.done.emit(E.detect_capabilities(self.ffmpeg))


class ProbeWorker(QThread):
    one = Signal(int, object)
    finished_all = Signal()

    def __init__(self, ffprobe, paths, start_row):
        super().__init__()
        self.ffprobe, self.paths, self.start_row = ffprobe, paths, start_row
        self.cancel = False

    def run(self):
        for i, pth in enumerate(self.paths):
            if self.cancel:
                break
            self.one.emit(self.start_row + i, E.probe(self.ffprobe, pth) if self.ffprobe
                          else E.MediaInfo(path=pth, error="ffprobe not found"))
        self.finished_all.emit()


_caffeinate = None


def keep_awake(on: bool):
    global _caffeinate
    if sys.platform == "darwin":   # keep the Mac awake while the queue runs
        import subprocess
        if on and _caffeinate is None:
            try:
                _caffeinate = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            except OSError:
                pass
        elif not on and _caffeinate is not None:
            _caffeinate.terminate()
            _caffeinate = None
        return
    if sys.platform != "win32":
        return
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


# --------------------------------------------------------------------------
# Control sections
# --------------------------------------------------------------------------
class Section(QFrame):
    """A titled control group (VIDEO / AUDIO) on the plugin faceplate."""

    def __init__(self, title, subtitle, accent, parent=None):
        super().__init__(parent)
        self.title, self.subtitle, self.accent = title, subtitle, accent
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 34, 16, 10)
        self.lay.setSpacing(6)
        self.header_right = QHBoxLayout()
        self.header_right.setContentsMargins(0, 0, 0, 0)
        self._hr = QWidget(self)
        self._hr.setLayout(self.header_right)

    def resizeEvent(self, e):
        w = self._hr.sizeHint().width()
        self._hr.setGeometry(self.width() - w - 14, 6, w, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor(255, 255, 255, 14))
        g.setColorAt(1, QColor(255, 255, 255, 5))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.setBrush(g)
        p.drawRoundedRect(r, 14, 14)
        # accent stripe + title
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent)
        p.drawRoundedRect(QRectF(16, 12, 4, 14), 2, 2)
        p.setPen(QColor("white"))
        f = font(9, QFont.Weight.Black, 2.5)
        p.setFont(f)
        p.drawText(QPointF(28, 24), self.title)
        p.setPen(C_MUTED)
        p.setFont(font(8.5))
        p.drawText(QPointF(28 + QFontMetrics(f).horizontalAdvance(self.title) + 12, 24), self.subtitle)


# --------------------------------------------------------------------------
# Surround / audio visualiser
# --------------------------------------------------------------------------
class AnalysisWorker(QThread):
    result = Signal(int, str, object)
    finished_all = Signal(int)

    def __init__(self, req_id, ffmpeg, info, settings, modes, workdir):
        super().__init__()
        self.req_id, self.ffmpeg, self.info, self.s = req_id, ffmpeg, info, settings
        self.modes, self.workdir = modes, workdir
        self.cancel = False

    def run(self):
        import subprocess
        for mode in self.modes:
            if self.cancel:
                break
            txt = f"sv_{self.req_id}_{mode.replace(' ', '').replace('.', '')}.txt"
            res = {"labels": E.analysis_labels(self.info, mode), "rms": [], "peak": [], "eb": {}, "error": ""}
            try:
                measured = None
                if mode != "Original" and self.s.audio_norm == "Normalize":
                    s2 = E.analysis_settings(self.s, mode)
                    m = subprocess.run(E.loudness_measure_command(self.ffmpeg, self.info, s2,
                                                                  E.analysis_excerpt(self.info)),
                                       capture_output=True, text=True, cwd=self.workdir, timeout=180,
                                       creationflags=E.CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
                    measured = E.parse_measure(s2, m.stderr)
                r = subprocess.run(E.analysis_command(self.ffmpeg, self.info, self.s, mode, txt, measured),
                                   capture_output=True, text=True, cwd=self.workdir, timeout=180,
                                   creationflags=E.CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
                path = os.path.join(self.workdir, txt)
                if r.returncode != 0 or not os.path.exists(path):
                    res["error"] = (r.stderr.strip().splitlines() or ["analysis failed"])[-1]
                else:
                    res.update(E.parse_levels(path))
                    res["eb"] = E.parse_ebur128(r.stderr)
                    width = len(res["rms"][0]) if res["rms"] else len(res["labels"])
                    if width != len(res["labels"]):   # trust what FFmpeg actually produced
                        res["labels"] = E.analysis_labels(E.MediaInfo(path="", channels=width), "Original")
                    os.remove(path)
            except Exception as e:  # noqa: BLE001
                res["error"] = str(e)
            self.result.emit(self.req_id, mode, res)
        self.finished_all.emit(self.req_id)


def _heat(t: float) -> QColor:
    stops = [(0.0, QColor("#15142c")), (0.30, QColor("#26307a")), (0.55, QColor("#3b8fe0")),
             (0.72, QColor("#4fd6f2")), (0.88, QColor("#ee6cc8")), (1.0, QColor("#fff1b8"))]
    t = max(0.0, min(1.0, t))
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if t <= b:
            k = (t - a) / (b - a)
            return QColor(int(ca.red() + (cb.red() - ca.red()) * k), int(ca.green() + (cb.green() - ca.green()) * k),
                          int(ca.blue() + (cb.blue() - ca.blue()) * k))
    return stops[-1][1]


class SurroundView(QWidget):
    """Top-down speaker room + per-channel meters + channel/time heat map for each audio mode."""
    CH_ANGLE = {"L": -30, "R": 30, "C": 0, "LFE": -24, "Ls": -110, "Rs": 110, "Lb": -150, "Rb": 150, "M": 0}
    CH_COLOR = {"L": C_CYAN, "R": C_CYAN, "C": C_GOLD, "LFE": C_PURPLE, "Ls": C_PINK, "Rs": C_PINK,
                "Lb": C_PINK, "Rb": C_PINK, "M": C_CYAN}
    CH_NAME = {"L": "Front L", "R": "Front R", "C": "Centre", "LFE": "LFE (sub)", "Ls": "Surround L",
               "Rs": "Surround R", "Lb": "Back L", "Rb": "Back R", "M": "Mono"}
    BLURB = {
        "Original": "The untouched source track, as it is today.",
        "Stereo": "Your clean-up only (noise reduction and loudness), with the original channel layout.",
        "5.1": "Spatial upmix: sound common to L and R is steered into the centre, bass into the LFE, and "
               "ambience and wide content into the surrounds.",
        "5.1 Hall": "Hall: compressed and lifted fronts, dialogue-enhanced centre, doubled LFE, and surrounds "
                    "pushed up with delay, a 3 kHz low-pass and widening, for a room-filling sound.",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data: dict[str, dict] = {}
        self.mode = "5.1"
        self.message = "Select a file to see what each surround mode does to its audio."
        self.excerpt = (0.0, 0.0)
        self.pos = 0.0
        self.playing = True
        self._t0 = time.time()
        self.seg = Segmented(E.ANALYSIS_MODES, "5.1", small=True, parent=self, tips={
            m: self.BLURB[m] for m in E.ANALYSIS_MODES})
        self.seg.changed.connect(self.set_mode)
        self.timer = QTimer(self, interval=40, timeout=self._tick)
        self.setMinimumHeight(300)
        self.setMouseTracking(True)

    # ---- data ----
    def clear(self, message):
        self.data = {}
        self.message = message
        self.timer.stop()
        self.update()

    def set_result(self, mode, res, excerpt):
        self.data[mode] = res
        self.excerpt = excerpt
        self.message = ""
        if not self.timer.isActive():
            self._t0 = time.time() - self.pos
            self.timer.start()
        self.update()

    def set_mode(self, m):
        self.mode = m
        self.seg.set_current(m)
        self.update()

    def _tick(self):
        d = self.data.get(self.mode)
        n = len(d["rms"]) if d else 0
        if not n:
            return
        if self.playing:
            self.pos = (time.time() - self._t0) % (n * E.ANALYSIS_STEP)
        self.update()

    def hideEvent(self, e):
        self.timer.stop()

    def showEvent(self, e):
        if self.data:
            self._t0 = time.time() - self.pos
            self.timer.start()

    # ---- geometry ----
    def resizeEvent(self, e):
        w = self.seg.sizeHint().width()
        self.seg.setGeometry(0, 0, min(w, self.width()), self.seg.height())

    def _areas(self):
        top = 32
        summary_h = 62
        body_h = self.height() - top - summary_h - 4
        room_w = min(self.width() * 0.46, body_h * 1.25)
        room = QRectF(0, top, room_w, body_h)
        rx = room_w + 14
        meter_h = body_h * 0.52
        meters = QRectF(rx + 4, top, self.width() - rx - 4, meter_h)
        heat = QRectF(rx + 30, top + meter_h + 22, self.width() - rx - 34, body_h - meter_h - 38)
        summary = QRectF(0, self.height() - summary_h, self.width(), summary_h)
        return room, meters, heat, summary

    def mousePressEvent(self, e):
        _, _, heat, _ = self._areas()
        d = self.data.get(self.mode)
        if d and d["rms"] and heat.adjusted(0, -4, 0, 4).contains(e.position()):
            n = len(d["rms"])
            self.pos = max(0.0, min(0.999, (e.position().x() - heat.left()) / heat.width())) * n * E.ANALYSIS_STEP
            self._t0 = time.time() - self.pos
        elif self._areas()[0].contains(e.position()):
            self.playing = not self.playing
            self._t0 = time.time() - self.pos
        self.update()

    # ---- helpers ----
    @staticmethod
    def _avg_db(rows, i):
        import math
        vals = [r[i] for r in rows if i < len(r)]
        if not vals:
            return -120.0
        p = sum(10 ** (v / 10) for v in vals) / len(vals)
        return 10 * math.log10(p) if p > 0 else -120.0

    def _level_now(self, d, i):
        rows = d["rms"]
        f = self.pos / E.ANALYSIS_STEP
        k = min(int(f), len(rows) - 1)
        k2 = min(k + 1, len(rows) - 1)
        t = f - int(f)
        a = rows[k][i] if i < len(rows[k]) else -120
        b = rows[k2][i] if i < len(rows[k2]) else -120
        return a * (1 - t) + b * t

    @staticmethod
    def _t(db):
        return max(0.0, min(1.0, (db + 60) / 60))

    # ---- painting ----
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        room, meters, heat, summary = self._areas()
        d = self.data.get(self.mode)
        # status (top-right)
        p.setFont(font(8))
        p.setPen(C_DIM)
        st, du = self.excerpt
        if d:
            info = f"{du:.0f} s excerpt from {E.fmt_time(st)}  ·  {'click the room to pause' if self.playing else 'paused'}"
        else:
            info = "analysing…" if not self.message else ""
        p.drawText(QRectF(self.seg.width() + 10, 0, self.width() - self.seg.width() - 10, 24),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, info)
        if self.message or not d:
            p.setPen(C_MUTED)
            p.setFont(font(9.5))
            p.drawText(QRectF(20, 40, self.width() - 40, self.height() - 60),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       self.message or f"Analysing “{self.mode}”…")
            return
        if d.get("error"):
            p.setPen(C_RED)
            p.setFont(font(9))
            p.drawText(room, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, d["error"])
            return
        labels = d["labels"]
        have = bool(d["rms"])
        now = {lab: (self._level_now(d, i) if have else -120) for i, lab in enumerate(labels)}
        avg = {lab: self._avg_db(d["rms"], i) for i, lab in enumerate(labels)}
        self._paint_room(p, room, labels, now, avg)
        self._paint_meters(p, meters, labels, now, avg, d)
        self._paint_heat(p, heat, labels, d)
        self._paint_summary(p, summary, labels, avg, d)

    def _paint_room(self, p, r, labels, now, avg):
        import math
        R = max(30.0, min((r.width() / 2 - 34) / 0.94, (r.height() - 90) / 1.34))
        cx, cy = r.center().x(), r.top() + 56 + R + (r.height() - 90 - 1.34 * R) / 2
        # floor rings
        floor = QRadialGradient(QPointF(cx, cy), R * 1.25)
        floor.setColorAt(0, QColor(80, 90, 200, 40))
        floor.setColorAt(1, QColor(80, 90, 200, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(floor)
        p.drawEllipse(QPointF(cx, cy), R * 1.25, R * 1.25)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for k, a in ((1.0, 40), (0.66, 22), (0.33, 14)):
            p.setPen(QPen(QColor(255, 255, 255, a), 1, Qt.PenStyle.DashLine if k < 1 else Qt.PenStyle.SolidLine))
            p.drawEllipse(QPointF(cx, cy), R * k, R * k)
        p.setPen(C_DIM)
        p.setFont(font(7, QFont.Weight.Bold, 1.5))
        p.drawText(QRectF(cx - 40, cy - R - 56, 80, 12), Qt.AlignmentFlag.AlignCenter, "SCREEN")
        p.setPen(QPen(QColor(255, 255, 255, 60), 2))
        p.drawLine(QPointF(cx - R * 0.6, cy - R - 42), QPointF(cx + R * 0.6, cy - R - 42))
        # all speaker positions of a 5.1 room (dim when this mode has no such channel)
        slots = list(dict.fromkeys(["L", "C", "R", "LFE", "Ls", "Rs"] + labels))
        for lab in slots:
            if lab not in self.CH_ANGLE:
                continue
            ang = math.radians(self.CH_ANGLE[lab])
            rad = R * (0.5 if lab == "LFE" else 1.0)
            x, y = cx + math.sin(ang) * rad, cy - math.cos(ang) * rad
            col = self.CH_COLOR.get(lab, C_BLUE)
            if lab not in labels:
                p.setPen(QPen(QColor(255, 255, 255, 35), 1, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(x, y), 9, 9)
                p.setPen(QColor(255, 255, 255, 50))
                p.setFont(font(7.5, QFont.Weight.DemiBold))
                ly = y - 24 if abs(self.CH_ANGLE[lab]) < 90 and lab != "LFE" else y + 11
                p.drawText(QRectF(x - 30, ly, 60, 12), Qt.AlignmentFlag.AlignCenter, lab)
                continue
            t = self._t(now[lab])
            # sound ray to the listener
            p.setPen(QPen(rgba(col, int(20 + 120 * t)), 1 + 3 * t))
            p.drawLine(QPointF(x, y), QPointF(cx + (x - cx) * 0.18, cy + (y - cy) * 0.18))
            # glow
            gr = 10 + 34 * t
            glow = QRadialGradient(QPointF(x, y), gr)
            glow.setColorAt(0, rgba(col, int(60 + 160 * t)))
            glow.setColorAt(1, rgba(col, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(x, y), gr, gr)
            # speaker body
            body = QRectF(x - 8, y - 8, 16, 16) if lab != "LFE" else QRectF(x - 10, y - 7, 20, 14)
            p.setBrush(QColor("#1b1a3a"))
            p.setPen(QPen(col, 1.6))
            p.drawRoundedRect(body, 4, 4)
            p.setBrush(rgba(col, int(80 + 175 * t)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(body.center(), 3 + 2 * t, 3 + 2 * t)
            p.setPen(C_TEXT)
            p.setFont(font(7.5, QFont.Weight.Bold))
            front = abs(self.CH_ANGLE[lab]) < 90 and lab != "LFE"
            ly = y - 33 if front else y + 10
            if lab == "LFE":
                lr = QRectF(x - 92, y - 11, 80, 12)
                al = Qt.AlignmentFlag.AlignRight
            else:
                lr = QRectF(x - 40, ly, 80, 12)
                al = Qt.AlignmentFlag.AlignCenter
            p.drawText(lr, al, lab)
            p.setPen(C_MUTED)
            p.setFont(font(7))
            p.drawText(lr.translated(0, 11), al, f"{avg[lab]:.0f} dB" if avg[lab] > -100 else "silent")
        # listener
        p.setBrush(QColor("#d9dcff"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), 9, 10)
        p.setBrush(QColor("#9da2e0"))
        p.drawEllipse(QPointF(cx - 9, cy), 2.5, 4)
        p.drawEllipse(QPointF(cx + 9, cy), 2.5, 4)
        p.setPen(QPen(QColor("#d9dcff"), 2))
        p.drawLine(QPointF(cx, cy - 10), QPointF(cx, cy - 14))
        if not self.playing:
            p.setPen(C_MUTED)
            p.setFont(font(7.5, QFont.Weight.Bold, 1.5))
            p.drawText(QRectF(cx - 40, cy + 14, 80, 12), Qt.AlignmentFlag.AlignCenter, "PAUSED")

    def _paint_meters(self, p, r, labels, now, avg, d):
        n = len(labels)
        if not n:
            return
        p.setFont(font(7))
        top, bot = r.top() + 6, r.bottom() - 30
        for db in (0, -12, -24, -36, -48, -60):
            y = bot - (bot - top) * self._t(db)
            p.setPen(QPen(QColor(255, 255, 255, 14), 1))
            p.drawLine(QPointF(r.left() + 22, y), QPointF(r.right(), y))
            p.setPen(C_DIM)
            p.drawText(QRectF(r.left() - 6, y - 6, 24, 12), Qt.AlignmentFlag.AlignRight, f"{db}")
        span = (r.width() - 28) / n
        bw = min(16.0, span * 0.55)
        f = self.pos / E.ANALYSIS_STEP
        k = min(int(f), len(d["peak"]) - 1) if d["peak"] else 0
        for i, lab in enumerate(labels):
            x = r.left() + 28 + span * i + (span - bw) / 2
            col = self.CH_COLOR.get(lab, C_BLUE)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 12))
            p.drawRoundedRect(QRectF(x, top, bw, bot - top), 3, 3)
            h = (bot - top) * self._t(now[lab])
            g = QLinearGradient(0, bot, 0, top)
            g.setColorAt(0, rgba(col, 120))
            g.setColorAt(1, col.lighter(130))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(x, bot - h, bw, h), 3, 3)
            # average marker + peak tick
            ya = bot - (bot - top) * self._t(avg[lab])
            p.setPen(QPen(QColor("white"), 1.5))
            p.drawLine(QPointF(x - 3, ya), QPointF(x + bw + 3, ya))
            if d["peak"]:
                pk = d["peak"][k][i] if i < len(d["peak"][k]) else -120
                yp = bot - (bot - top) * self._t(pk)
                p.setPen(QPen(C_ORANGE, 2))
                p.drawLine(QPointF(x, yp), QPointF(x + bw, yp))
            p.setPen(C_TEXT)
            p.setFont(font(7.5, QFont.Weight.Bold))
            p.drawText(QRectF(x - 14, bot + 4, bw + 28, 12), Qt.AlignmentFlag.AlignCenter, lab)
            p.setFont(font(7))
        p.setPen(C_DIM)
        p.setFont(font(7))
        p.drawText(QRectF(r.left(), bot + 17, r.width(), 12), Qt.AlignmentFlag.AlignCenter,
                   "bar = now   white = average   orange = peak")

    def _paint_heat(self, p, r, labels, d):
        rows = d["rms"]
        n = len(labels)
        if not rows or not n:
            return
        p.setPen(C_MUTED)
        p.setFont(font(8))
        p.drawText(QRectF(r.left(), r.top() - 16, r.width(), 14), Qt.AlignmentFlag.AlignLeft,
                   "Over time  ·  click to jump")
        rh = r.height() / n
        cw = r.width() / len(rows)
        for i, lab in enumerate(labels):
            y = r.top() + rh * i
            p.setPen(self.CH_COLOR.get(lab, C_BLUE))
            p.setFont(font(7.5, QFont.Weight.Bold))
            p.drawText(QRectF(r.left() - 34, y, 30, rh), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, lab)
            for j, row in enumerate(rows):
                v = row[i] if i < len(row) else -120
                p.fillRect(QRectF(r.left() + cw * j, y + 1, cw + 0.6, rh - 2), _heat(self._t(v)))
        px = r.left() + r.width() * (self.pos / (len(rows) * E.ANALYSIS_STEP))
        p.setPen(QPen(QColor("white"), 2))
        p.drawLine(QPointF(px, r.top() - 3), QPointF(px, r.bottom() + 3))
        p.setPen(C_DIM)
        p.setFont(font(7))
        st, du = self.excerpt
        for k in range(5):
            x = r.left() + r.width() * k / 4
            box = QRectF(x - 25, r.bottom() + 2, 50, 12)
            al = Qt.AlignmentFlag.AlignCenter
            if k == 0:
                box, al = QRectF(x, r.bottom() + 2, 50, 12), Qt.AlignmentFlag.AlignLeft
            elif k == 4:
                box, al = QRectF(x - 50, r.bottom() + 2, 50, 12), Qt.AlignmentFlag.AlignRight
            p.drawText(box, al, E.fmt_time(st + du * k / 4))

    def _paint_summary(self, p, r, labels, avg, d):
        eb = d.get("eb", {})
        bits = []
        front = [avg[l] for l in ("L", "R") if l in avg]
        fdb = max(front) if front else None
        if fdb is not None and fdb > -100:
            if "C" in avg:
                bits.append(f"centre {avg['C'] - fdb:+.1f} dB")
            rear = [avg[l] for l in ("Ls", "Rs") if l in avg]
            if rear:
                bits.append(f"surrounds {max(rear) - fdb:+.1f} dB")
            if "LFE" in avg:
                bits.append(f"LFE {avg['LFE'] - fdb:+.1f} dB")
        if bits:
            bits[0] = bits[0][0].upper() + bits[0][1:]
            rel = "  ·  ".join(bits) + " vs the front pair"
        else:
            rel = {1: "Mono", 2: "Stereo"}.get(len(labels), f"{len(labels)} channels")
        loud = ""
        if "I" in eb:
            loud = f"{eb['I']:.1f} LUFS" + (f"  ·  peak {eb['TP']:.1f} dBFS" if "TP" in eb else "") + \
                   (f"  ·  range {eb['LRA']:.1f} LU" if "LRA" in eb else "")
        orig = self.data.get("Original", {}).get("eb", {})
        if self.mode != "Original" and "I" in orig and "I" in eb:
            loud += f"   (source {orig['I']:.1f} LUFS)"
        p.setPen(C_ORANGE)
        p.setFont(font(8.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(r.left(), r.top(), r.width(), 15), Qt.AlignmentFlag.AlignLeft, rel)
        p.setPen(C_GOLD)
        p.drawText(QRectF(r.left(), r.top() + 15, r.width(), 15), Qt.AlignmentFlag.AlignLeft, loud)
        p.setPen(C_MUTED)
        p.setFont(font(8))
        p.drawText(QRectF(r.left(), r.top() + 31, r.width(), r.height() - 31),
                   Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, self.BLURB.get(self.mode, ""))


# --------------------------------------------------------------------------
# Updates
# --------------------------------------------------------------------------
class CheckWorker(QThread):
    done = Signal(object, object)

    def __init__(self, ff_version, channel, do_app=True, do_ff=True):
        super().__init__()
        self.ff_version, self.channel, self.do_app, self.do_ff = ff_version, channel, do_app, do_ff

    def run(self):
        app_r = U.check_app(VERSION) if self.do_app else None
        ff_r = U.check_ffmpeg(self.ff_version, self.channel) if self.do_ff else None
        self.done.emit(app_r, ff_r)


class DownloadWorker(QThread):
    progress = Signal(float, float)
    status = Signal(str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, info: dict):
        super().__init__()
        self.info = info
        self.cancel = False

    def run(self):
        i = self.info
        try:
            folder = os.path.join(U.data_dir(), "downloads")
            os.makedirs(folder, exist_ok=True)
            dest = os.path.join(folder, i["asset_name"])
            self.status.emit("Downloading…")
            U.download(i["asset_url"], dest, lambda d, t: self.progress.emit(d, t),
                       lambda: self.cancel, i.get("size", 0))
            self.status.emit("Verifying checksum…")
            err = U.verify(dest, i.get("sha_url", ""), i["asset_name"])
            if err:
                os.remove(dest)
                raise IOError(err)
            if i["kind"] == "ffmpeg":
                self.status.emit("Installing…")
                exe = U.install_ffmpeg_zip(dest)
                try:
                    os.remove(dest)
                except OSError:
                    pass
                self.finished_ok.emit(exe)
            else:
                self.finished_ok.emit(dest)
        except U.Cancelled:
            self.failed.emit("Cancelled.")
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e) or e.__class__.__name__)


class Bar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.frac, self.text = 0.0, ""
        self.setFixedHeight(22)

    def set(self, frac, text):
        self.frac, self.text = max(0.0, min(1.0, frac)), text
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setPen(QPen(QColor("#33335f"), 1))
        p.setBrush(QColor("#15142c"))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        if self.frac > 0:
            fr = QRectF(r.left() + 2, r.top() + 2, max(r.height() - 4, (r.width() - 4) * self.frac), r.height() - 4)
            g = QLinearGradient(fr.topLeft(), fr.topRight())
            g.setColorAt(0, C_BLUE)
            g.setColorAt(1, C_CYAN)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(fr, fr.height() / 2, fr.height() / 2)
        p.setPen(C_TEXT)
        p.setFont(font(8, QFont.Weight.DemiBold))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text)


class UpdatePane(Card):
    """One update target (the app or FFmpeg) inside the Updates window."""
    install = Signal()
    skip = Signal()

    def __init__(self, number, title, parent=None):
        super().__init__(number, title, parent)
        self.link = LinkButton("Release page")
        self.header_right.addWidget(self.link)
        self.url = ""
        self.link.clicked.connect(lambda: self.url and QDesktopServices.openUrl(QUrl(self.url)))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        self.cur = Caption("--", 9.5, C_TEXT, QFont.Weight.Medium)
        self.new = Caption("Checking…", 9.5, C_TEXT, QFont.Weight.DemiBold)
        for w in (self.cur, self.new):
            w.setWordWrap(True)
            w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(Caption("Installed", 8.5, C_MUTED, QFont.Weight.DemiBold), 0, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.cur, 0, 1)
        grid.addWidget(Caption("Latest", 8.5, C_MUTED, QFont.Weight.DemiBold), 1, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.new, 1, 1)
        grid.setColumnStretch(1, 1)
        self.body.addLayout(grid)
        self.extra = QVBoxLayout()
        self.body.addLayout(self.extra)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setStyleSheet(f"QPlainTextEdit{{background:rgba(0,0,0,70);color:#cfd3f2;border:1px solid #2e2d5a;"
                                 f"border-radius:8px;font: 9pt '{FONT}';padding:6px}}")
        self.body.addWidget(self.notes, 1)
        self.bar = Bar()
        self.body.addWidget(self.bar)
        btns = QHBoxLayout()
        self.skip_btn = Pill("Skip this version", "ghost", h=34, size=9)
        self.skip_btn.clicked.connect(self.skip)
        self.go_btn = Pill("Download & install", "lime", h=38, size=10)
        self.go_btn.clicked.connect(self.install)
        btns.addWidget(self.skip_btn)
        btns.addStretch(1)
        btns.addWidget(self.go_btn)
        self.body.addLayout(btns)
        self.set_idle(False)

    def set_idle(self, can_install, label="Download & install"):
        self.go_btn.setText(label)
        self.go_btn.setMinimumWidth(QFontMetrics(self.go_btn._f).horizontalAdvance(label) + 40)
        self.go_btn.setEnabled(can_install)
        self.skip_btn.setEnabled(can_install)
        self.go_btn.set_style("lime")


class UpdateDialog(QWidget):
    """Shown from the Updates button, or automatically when a check finds something new."""

    def __init__(self, main: "Main"):
        super().__init__(main, Qt.WindowType.Window)
        self.main = main
        self.setWindowTitle(f"{APP_NAME} — Updates")
        self.setWindowIcon(make_icon())
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(1040, 640)
        self.app_info = None
        self.ff_info = None
        self.worker = None
        self.dl = None
        self._noise = main._noise

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 16)
        root.setSpacing(14)
        hdr = QHBoxLayout()
        logo = QWidget()
        logo.setFixedSize(46, 46)
        logo.paintEvent = lambda e, w=logo: (lambda p: (paint_logo(p, QRectF(0, 0, 46, 46)), p.end()))(QPainter(w))
        hdr.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        tv.addWidget(Caption("Updates", 16, QColor("white"), QFont.Weight.Bold))
        self.when = Caption("Checks GitHub for a new version of this app and a newer FFmpeg build.", 8.5)
        tv.addWidget(self.when)
        hdr.addLayout(tv)
        hdr.addStretch(1)
        root.addLayout(hdr)

        row = QHBoxLayout()
        row.setSpacing(14)
        self.app_pane = UpdatePane(1, APP_NAME)
        self.app_pane.url = f"https://github.com/{U.APP_REPO}/releases"
        self.app_pane.install.connect(self.install_app)
        self.app_pane.skip.connect(lambda: self.skip("app"))
        self.ff_pane = UpdatePane(2, "FFmpeg")
        self.ff_pane.link.setText("FFmpeg-Builds")
        self.ff_pane.url = f"https://github.com/{U.FFMPEG_REPO}/releases/latest"
        self.ff_pane.install.connect(self.install_ffmpeg)
        self.ff_pane.skip.connect(lambda: self.skip("ffmpeg"))
        ch = QHBoxLayout()
        ch.addWidget(Caption("Channel", 8.5, C_MUTED, QFont.Weight.DemiBold))
        self.channel = Segmented(["Stable", "Nightly"], main.qs.value("ffmpeg_channel", "Stable"), small=True, tips={
            "Stable": "Newest numbered FFmpeg release (recommended).",
            "Nightly": "Latest development (master) build: newest features, less tested."})
        self.channel.changed.connect(self.on_channel)
        ch.addWidget(self.channel)
        ch.addStretch(1)
        self.ff_pane.extra.addLayout(ch)
        row.addWidget(self.app_pane, 1)
        row.addWidget(self.ff_pane, 1)
        root.addLayout(row, 1)

        foot = QHBoxLayout()
        self.auto_t = Toggle("Check for updates when the app starts",
                             main.qs.value("auto_update", "true") == "true")
        self.auto_t.toggled.connect(lambda v: main.qs.setValue("auto_update", "true" if v else "false"))
        foot.addWidget(self.auto_t)
        foot.addStretch(1)
        self.again = Pill("Check again", "cyan", h=34, size=9.5)
        self.again.clicked.connect(self.check)
        close = Pill("Close", "ghost", h=34, size=9.5)
        close.clicked.connect(self.close)
        foot.addWidget(self.again)
        foot.addWidget(close)
        root.addLayout(foot)

    def paintEvent(self, e):
        Main.paintEvent(self, e)

    # ---- checking ----
    def check(self):
        if self.worker and self.worker.isRunning():
            return
        for pane in (self.app_pane, self.ff_pane):
            pane.new.setText("Checking…")
            pane.new.setStyleSheet(f"color:{C_TEXT.name()}")
            pane.set_idle(False)
            pane.bar.set(0, "")
        self.show_current()
        self.worker = CheckWorker(self.main.caps.version if self.main.ffmpeg else "", self.channel.current)
        self.worker.done.connect(self.show_results)
        self.worker.start()

    def show_current(self):
        self.app_pane.cur.setText(f"{VERSION}" + ("" if getattr(sys, "frozen", False) else "  (running from source)"))
        if self.main.ffmpeg:
            managed = U.managed_ffmpeg() and os.path.normcase(U.managed_ffmpeg()) == os.path.normcase(self.main.ffmpeg)
            self.ff_pane.cur.setText(f"{self.main.caps.version}\n{self.main.ffmpeg}"
                                     + ("   (installed by this app)" if managed else ""))
        else:
            self.ff_pane.cur.setText("Not found")

    def show_results(self, app_r, ff_r):
        self.main.qs.setValue("last_update_check", time.time())
        self.when.setText(f"Last checked {time.strftime('%H:%M')} · sources: github.com/{U.APP_REPO} and "
                          f"github.com/{U.FFMPEG_REPO}")
        if app_r is not None:
            self.app_info = app_r
            self.render_app()
        if ff_r is not None:
            self.ff_info = ff_r
            self.render_ff()
        self.main.on_update_results(app_r, ff_r, from_dialog=True)

    def render_app(self):
        r, pane = self.app_info, self.app_pane
        pane.url = r["html_url"]
        if r["error"]:
            pane.new.setText(r["error"])
            pane.new.setStyleSheet(f"color:{C_MUTED.name()}")
            pane.notes.setPlainText("When a new version is published as a GitHub release with the .exe attached, "
                                    "it will show up here.")
            return
        pane.notes.setPlainText(r["notes"] or "(no release notes)")
        if not r["newer"]:
            pane.new.setText(f"{r['latest']}  ·  you're up to date")
            pane.new.setStyleSheet(f"color:{C_GREEN.name()}")
            pane.set_idle(False)
            return
        pane.new.setText(f"{r['latest']}  ·  released {r['published']}")
        pane.new.setStyleSheet(f"color:{C_LIME.name()}")
        if not r["asset_url"]:
            pane.notes.appendPlainText("\n(This release has no " + ("Mac download" if E.IS_MAC else ".exe")
                                       + " attached — use the release page.)")
        elif not U.can_self_update():
            pane.set_idle(True, "Download")
            pane.notes.appendPlainText("\n(It will download the new version and show it in Finder.)" if E.IS_MAC else
                                       "\n(This copy can't replace itself — it will download the new .exe "
                                       "and show it in Explorer.)")
        else:
            pane.set_idle(True, f"Download & install  ·  {E.fmt_size(r['size'])}")

    def render_ff(self):
        r, pane = self.ff_info, self.ff_pane
        if r["error"]:
            pane.new.setText(r["error"])
            pane.new.setStyleSheet(f"color:{C_RED.name()}")
            return
        pane.notes.setPlainText(
            f"{r['reason'] or 'Your FFmpeg is current for this channel.'}\n\n"
            f"Package: {r['asset_name']}\n"
            f"Static Windows 64-bit GPL build from FFmpeg-Builds: NVENC HEVC/AV1, libplacebo (GPU EWA), "
            f"zimg, x265, SVT-AV1 and more.\n\n"
            f"Installs into {U.managed_ffmpeg_dir()}\nand this app switches to it. Your other FFmpeg copies "
            f"(PATH, HP, etc.) are not touched. Verified with the published SHA-256 checksum.")
        if r["newer"]:
            pane.new.setText(r["latest"])
            pane.new.setStyleSheet(f"color:{C_LIME.name()}")
            pane.set_idle(True, f"Download & install  ·  {E.fmt_size(r['size'])}")
        else:
            pane.new.setText(f"{r['latest']}  ·  you're up to date")
            pane.new.setStyleSheet(f"color:{C_GREEN.name()}")
            pane.set_idle(True, "Reinstall")
            pane.skip_btn.setEnabled(False)
            pane.go_btn.set_style("ghost")

    def on_channel(self, ch):
        self.main.qs.setValue("ffmpeg_channel", ch)
        self.ff_pane.new.setText("Checking…")
        self.ff_pane.set_idle(False)
        w = CheckWorker(self.main.caps.version if self.main.ffmpeg else "", ch, do_app=False)
        w.done.connect(self.show_results)
        self._chw = w
        w.start()

    def skip(self, kind):
        info = self.app_info if kind == "app" else self.ff_info
        if not info:
            return
        key = info.get("latest") if kind == "app" else info.get("published", "") + info.get("asset_name", "")
        self.main.qs.setValue(f"skip_{kind}", key)
        pane = self.app_pane if kind == "app" else self.ff_pane
        pane.new.setText(pane.new.text() + "  ·  skipped")
        pane.set_idle(False)
        self.main.on_update_results(None, None, from_dialog=True)

    # ---- downloading ----
    def _start_download(self, info, pane, on_ok):
        if self.dl and self.dl.isRunning():
            if self.dl.info is info:
                self.dl.cancel = True
            return
        self.dl = DownloadWorker(info)
        pane.go_btn.setText("Cancel")
        pane.go_btn.set_style("red")
        pane.skip_btn.setEnabled(False)
        self.again.setEnabled(False)
        t0 = time.time()

        def prog(d, t):
            speed = d / max(0.1, time.time() - t0)
            pane.bar.set(d / t if t else 0, f"{E.fmt_size(d)} of {E.fmt_size(t)}  ·  {E.fmt_size(speed)}/s"
                         if t else E.fmt_size(d))

        def fail(msg):
            pane.bar.set(0, msg)
            self.again.setEnabled(True)
            self.render_app() if info["kind"] == "app" else self.render_ff()
            pane.bar.set(0, msg)

        def ok(path):
            self.again.setEnabled(True)
            pane.bar.set(1, "Done")
            on_ok(path)

        self.dl.progress.connect(prog)
        self.dl.status.connect(lambda s: pane.bar.set(pane.bar.frac, s))
        self.dl.failed.connect(fail)
        self.dl.finished_ok.connect(ok)
        self.dl.start()

    def install_ffmpeg(self):
        if not self.ff_info or not self.ff_info.get("asset_url"):
            return
        if self.main.is_running() and not (self.dl and self.dl.isRunning()):
            QMessageBox.information(self, APP_NAME, "Finish or stop the encode queue first — FFmpeg is in use.")
            return
        self._start_download(self.ff_info, self.ff_pane, self.ffmpeg_installed)

    def ffmpeg_installed(self, exe):
        self.main.use_ffmpeg(exe)
        self.ff_pane.new.setText("Installed — this app now uses the new FFmpeg.")
        self.ff_pane.new.setStyleSheet(f"color:{C_GREEN.name()}")
        self.ff_pane.set_idle(False)
        self.ff_pane.cur.setText(f"(re-checking…)\n{exe}")
        QTimer.singleShot(4000, self.show_current)

    def install_app(self):
        if not self.app_info or not self.app_info.get("asset_url"):
            QDesktopServices.openUrl(QUrl(self.app_pane.url))
            return
        self._start_download(self.app_info, self.app_pane, self.app_downloaded)

    def app_downloaded(self, path):
        if not U.can_self_update():
            if E.IS_MAC:
                QProcess.startDetached("open", ["-R", path])
                self.app_pane.new.setText("Downloaded — open it and drag the new app to Applications.")
            else:
                QProcess.startDetached("explorer", ["/select,", os.path.normpath(path)])
                self.app_pane.new.setText("Downloaded — replace your copy with the new .exe.")
            self.app_pane.set_idle(False)
            return
        if self.main.is_running():
            ans = QMessageBox.question(self, APP_NAME, "The update is ready, but an encode is running.\n\n"
                                       "Stop the queue and restart now?")
        else:
            ans = QMessageBox.question(self, APP_NAME, f"{self.app_info['latest']} is downloaded and verified.\n\n"
                                       f"Restart {APP_NAME} now to finish updating?")
        if ans != QMessageBox.StandardButton.Yes:
            self.app_pane.new.setText("Downloaded — it will install the next time you click Download & install.")
            self.app_pane.set_idle(True, "Restart & install")
            self.app_pane.go_btn.clicked.disconnect()
            self.app_pane.go_btn.clicked.connect(lambda: self.app_downloaded(path))
            return
        self.main.stop_flag = True
        self.main._force_close = True
        U.stage_app_update(path)
        self.main.close()

    def closeEvent(self, e):
        if self.dl and self.dl.isRunning():
            if QMessageBox.question(self, APP_NAME, "A download is in progress. Cancel it?") \
                    != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self.dl.cancel = True
            self.dl.wait(5000)
        super().closeEvent(e)


# --------------------------------------------------------------------------
# Startup splash
# --------------------------------------------------------------------------
class Splash(QWidget):
    """Frameless start-up card: logo, overall percentage and a checklist of start-up items."""
    STEPS = [("settings", "Loading settings"), ("license", "Checking license"),
             ("ffmpeg", "Locating FFmpeg"), ("ui", "Building interface"), ("luts", "Loading LUTs"),
             ("restore", "Restoring last session"), ("caps", "Checking NVENC, x265 and GPU scaler")]

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.SplashScreen
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowIcon(make_icon())
        self.setWindowTitle(APP_NAME)
        self.setFixedSize(600, 380)
        self.state = {k: "wait" for k, _ in self.STEPS}   # wait / run / ok / warn
        self.note = {}
        self.text = "Starting…"
        self.pct = 0.0        # target
        self.shown = 0.0      # eased value on screen
        self._t0 = time.monotonic()
        self.anim = QTimer(self, interval=16, timeout=self._tick)
        self.anim.start()
        scr = QApplication.primaryScreen()
        if scr:
            g = scr.availableGeometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)

    def _tick(self):
        if abs(self.pct - self.shown) > 0.05:
            self.shown += (self.pct - self.shown) * 0.18
        self.update()

    def step(self, key, pct=None, text=None, state="run", note=""):
        """Mark `key` with `state`; any other item still running is marked done."""
        for k, s in self.state.items():
            if s == "run" and k != key:
                self.state[k] = "ok"
        self.state[key] = state
        if note:
            self.note[key] = note
        if pct is not None:
            self.pct = max(self.pct, float(pct))
        label = dict(self.STEPS)[key]
        self.text = text or (label + "…" if state == "run" else label + (f" — {note}" if note else " — done"))
        self.pump()

    def pump(self, ms=0):
        end = time.monotonic() + ms / 1000
        while True:
            QApplication.processEvents()
            if time.monotonic() >= end:
                break
            time.sleep(0.008)

    def finish(self):
        for k, s in self.state.items():
            if s in ("run", "wait"):
                self.state[k] = "ok"
        self.pct = 100
        self.text = "Ready"
        t = time.monotonic()
        while self.shown < 99.5 and time.monotonic() - t < 0.8:
            self.pump(16)
        self.shown = 100
        self.pump(250)
        self.anim.stop()
        self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        # drop shadow
        for i in range(8, 0, -2):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 10))
            p.drawRoundedRect(r.adjusted(-i, -i + 3, i, i + 3), 18 + i, 18 + i)
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.save()
        p.setClipPath(path)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, C_BG_TOP)
        g.setColorAt(1, C_BG_BOT)
        p.fillRect(r, g)
        for cx, cy, rad, col in ((0.08, 0.0, 0.6, rgba(C_BLUE, 60)), (1.0, 0.45, 0.55, rgba(C_PURPLE, 45)),
                                 (0.45, 1.1, 0.5, rgba(C_CYAN2, 30))):
            rg = QRadialGradient(QPointF(r.x() + r.width() * cx, r.y() + r.height() * cy), r.width() * rad)
            rg.setColorAt(0, col)
            rg.setColorAt(1, rgba(col, 0))
            p.fillRect(r, rg)
        p.restore()
        p.setPen(QPen(C_EDGE, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 18, 18)

        # header: logo + title
        x0, y0 = r.x() + 30, r.y() + 26
        paint_logo(p, QRectF(x0, y0, 70, 70))
        p.setPen(C_TEXT)
        p.setFont(font(21, QFont.Weight.Bold))
        p.drawText(QRectF(x0 + 88, y0 + 4, 380, 34), Qt.AlignmentFlag.AlignVCenter, APP_NAME)
        p.setPen(C_MUTED)
        p.setFont(font(9.5))
        p.drawText(QRectF(x0 + 89, y0 + 38, 380, 20), Qt.AlignmentFlag.AlignVCenter,
                   f"{VERSION}   ·   SDR → 4K HDR10   ·   by Streaming Idiot")

        # big percentage, top right
        p.setPen(C_CYAN)
        p.setFont(font(26, QFont.Weight.Bold))
        p.drawText(QRectF(r.right() - 160, y0 + 4, 130, 40),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{int(round(self.shown))}%")
        p.setPen(C_DIM)
        p.setFont(font(8, QFont.Weight.DemiBold, 1.2))
        p.drawText(QRectF(r.right() - 160, y0 + 44, 130, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "LOADED")

        # checklist, two columns
        top = y0 + 96
        colw = (r.width() - 60) / 2
        for i, (k, label) in enumerate(self.STEPS):
            cx = x0 + (i % 2) * colw
            cy = top + (i // 2) * 30
            st = self.state[k]
            dot = QPointF(cx + 9, cy + 11)
            if st == "ok":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(rgba(C_GREEN, 40))
                p.drawEllipse(dot, 9, 9)
                p.setPen(QPen(C_GREEN, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                tick = QPainterPath()
                tick.moveTo(dot.x() - 4, dot.y())
                tick.lineTo(dot.x() - 1, dot.y() + 3.5)
                tick.lineTo(dot.x() + 4.5, dot.y() - 3.5)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(tick)
            elif st == "warn":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(rgba(C_ORANGE, 45))
                p.drawEllipse(dot, 9, 9)
                p.setPen(QPen(C_ORANGE, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(dot.x(), dot.y() - 4.5), QPointF(dot.x(), dot.y() + 1))
                p.drawPoint(QPointF(dot.x(), dot.y() + 4.5))
            elif st == "run":
                p.setPen(QPen(rgba(C_CYAN, 50), 2.2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(dot, 7.5, 7.5)
                ang = int(((time.monotonic() - self._t0) * 360 * 1.4) % 360)
                p.setPen(QPen(C_CYAN, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(QRectF(dot.x() - 7.5, dot.y() - 7.5, 15, 15), -ang * 16, 110 * 16)
            else:
                p.setPen(QPen(C_DIM, 1.4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(dot, 6.5, 6.5)
            p.setPen({"ok": C_TEXT, "warn": C_ORANGE, "run": C_CYAN}.get(st, C_DIM))
            p.setFont(font(9.5, QFont.Weight.DemiBold if st == "run" else QFont.Weight.Normal))
            txt = label + (f" — {self.note[k]}" if k in self.note else "")
            w_item = colw * 2 if (i % 2 == 0 and i == len(self.STEPS) - 1) else colw   # lone last item spans
            fm = QFontMetricsF(p.font())
            txt = fm.elidedText(txt, Qt.TextElideMode.ElideRight, w_item - 34)
            p.drawText(QRectF(cx + 26, cy, w_item - 30, 22), Qt.AlignmentFlag.AlignVCenter, txt)

        # progress bar
        by = r.bottom() - 62
        bar = QRectF(x0, by, r.width() - 60, 10)
        p.setPen(QPen(C_EDGE, 1))
        p.setBrush(C_DISPLAY)
        p.drawRoundedRect(bar, 5, 5)
        fill = QRectF(bar.x(), bar.y(), max(10.0, bar.width() * self.shown / 100), bar.height())
        bg = QLinearGradient(bar.topLeft(), bar.topRight())
        bg.setColorAt(0, QColor("#5ee3ff"))
        bg.setColorAt(0.55, QColor("#5b7cff"))
        bg.setColorAt(1, QColor("#9a5cff"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(fill, 5, 5)
        # moving sheen
        sx = bar.x() + ((time.monotonic() - self._t0) * 260) % (bar.width() + 120) - 60
        sh = QLinearGradient(QPointF(sx - 40, 0), QPointF(sx + 40, 0))
        sh.setColorAt(0, QColor(255, 255, 255, 0))
        sh.setColorAt(0.5, QColor(255, 255, 255, 80))
        sh.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(sh)
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(fill, 5, 5)
        p.setClipPath(clip)
        p.drawRect(fill)
        p.restore()

        # status line
        p.setPen(C_MUTED)
        p.setFont(font(9))
        p.drawText(QRectF(x0, by + 18, bar.width() - 80, 22), Qt.AlignmentFlag.AlignVCenter, self.text)
        p.setPen(C_DIM)
        p.drawText(QRectF(x0, by + 18, bar.width(), 22),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   f"{sum(s in ('ok', 'warn') for s in self.state.values())} of {len(self.STEPS)} checked")


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
COL_CHK, COL_FILE, COL_SRC, COL_FPS, COL_LEN, COL_OUT, COL_STATUS = range(7)


class Main(QWidget):
    def __init__(self, splash: "Splash | None" = None):
        super().__init__()
        step = splash.step if splash else (lambda *a, **k: None)
        self.setWindowTitle(f"{APP_NAME} — by Streaming Idiot")
        self.setWindowIcon(make_icon())
        self.setAcceptDrops(True)
        self.qs = QSettings("StreamingIdiot", "SIUpscaleHDR")
        self.s = E.Settings.from_dict(json.loads(self.qs.value("settings", "{}") or "{}"))
        self.extra_luts = json.loads(self.qs.value("extra_luts", "[]") or "[]")
        step("ffmpeg", 32)
        self.ffmpeg, self.ffprobe = E.find_ffmpeg(self.qs.value("ffmpeg", "") or None)
        if self.ffmpeg:
            step("ffmpeg", 40, state="ok", note="found")
        else:
            step("ffmpeg", 40, state="warn", note="not found")
        self.caps = E.Capabilities()
        self.infos: list[E.MediaInfo] = []
        self.probe_worker = None
        self.proc: QProcess | None = None
        self.queue: list[int] = []
        self.cur_row = -1
        self.cur_dst = ""
        self.cur_start = 0.0
        self.queue_start = 0.0
        self.stop_flag = False
        self.skip_flag = False
        self.prog = {}
        self.stderr_tail = deque(maxlen=60)
        self.done_count = 0
        self.workdir = tempfile.mkdtemp(prefix="si_upscale_")
        self._applying = False
        self._noise = self._make_noise()
        self.preview_procs: list[QProcess] = []
        self.upd_dialog = None
        self.upd_results = (None, None)
        self._auto_checked = False
        self._force_close = False
        self.preview_timer = QTimer(self, singleShot=True, interval=350, timeout=self.render_preview)
        self.analysis_timer = QTimer(self, singleShot=True, interval=500, timeout=self.run_analysis)
        self.analysis_cache: dict = {}
        self.analysis_worker = None
        self.analysis_req = 0
        self.analysis_key = None

        step("ui", 46)
        self.build_ui()
        step("luts", 68)
        self.load_luts()
        self.apply_settings_to_ui()
        step("restore", 76)
        self.restore_paths()
        self.resize(1440, 960)
        geo = self.qs.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        self.set_view(self.qs.value("view", "Simple"))
        self.cap_worker = None
        if self.ffmpeg:
            step("caps", 82)
            self.status_line.setText("Checking FFmpeg, NVENC and GPU scaler…")
            self.cap_worker = CapWorker(self.ffmpeg)
            self.cap_worker.done.connect(self.on_caps)
            self.cap_worker.start()
        else:
            step("caps", 95, state="warn", note="needs FFmpeg")
            self.status_line.setText("FFmpeg not found. Click “Updates” to download it, or “FFmpeg…” to locate it.")
            self.status_line.setStyleSheet(f"color:{C_RED.name()}")
            QTimer.singleShot(1200, lambda: self.open_updates(check=True))

    # ---------------- background ----------------
    def _make_noise(self):
        img = QImage(160, 160, QImage.Format.Format_ARGB32)
        rnd = random.Random(7)
        for y in range(160):
            for x in range(160):
                v = rnd.randint(0, 255)
                img.setPixelColor(x, y, QColor(v, v, v, 7))
        return QPixmap.fromImage(img)

    def paintEvent(self, _):
        p = QPainter(self)
        r = self.rect()
        g = QLinearGradient(0, 0, 0, r.height())
        g.setColorAt(0, C_BG_TOP)
        g.setColorAt(1, C_BG_BOT)
        p.fillRect(r, g)
        for cx, cy, rad, col in ((0.1, 0.0, 0.55, rgba(C_BLUE, 38)), (0.95, 0.35, 0.5, rgba(C_PURPLE, 30)),
                                 (0.4, 1.05, 0.5, rgba(C_CYAN2, 22))):
            rg = QRadialGradient(QPointF(r.width() * cx, r.height() * cy), r.width() * rad)
            rg.setColorAt(0, col)
            rg.setColorAt(1, rgba(col, 0))
            p.fillRect(r, rg)
        p.drawTiledPixmap(r, self._noise)

    # ---------------- UI construction ----------------
    def build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 14)
        root.setSpacing(14)

        # ---- header ----
        hdr = QHBoxLayout()
        hdr.setSpacing(14)
        logo = QWidget()
        logo.setFixedSize(58, 58)
        logo.paintEvent = lambda e, w=logo: (lambda p: (paint_logo(p, QRectF(0, 0, 58, 58)), p.end()))(QPainter(w))
        hdr.addWidget(logo)
        title = QWidget()
        title.setFixedSize(300, 58)

        def paint_title(e, w=title):
            p = QPainter(w)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            f1 = font(20, QFont.Weight.Black, 1.0)
            p.setFont(f1)
            fm = QFontMetrics(f1)
            p.setPen(QColor("white"))
            base = 34
            p.drawText(QPointF(0, base), "UPSCALE")
            x = fm.horizontalAdvance("UPSCALE ") + 2
            wh = fm.horizontalAdvance("HDR")
            g = QLinearGradient(x, 0, x + wh, 0)
            g.setColorAt(0, QColor("#4fd6f2"))
            g.setColorAt(0.5, QColor("#9a7bff"))
            g.setColorAt(1, QColor("#ee6cc8"))
            path = QPainterPath()
            path.addText(QPointF(x, base), f1, "HDR")
            p.fillPath(path, g)
            p.setPen(C_MUTED)
            p.setFont(font(8, QFont.Weight.DemiBold))
            p.drawText(QPointF(x + wh + 6, base), VERSION)
            p.setFont(font(7, QFont.Weight.Bold, 3.0))
            p.setPen(QColor("#8d8dbb"))
            p.drawText(QPointF(2, base + 16), "BY STREAMING IDIOT")
            p.end()
        title.paintEvent = paint_title
        hdr.addWidget(title)
        hdr.addStretch(1)
        self.preset_combo = SICombo("Preset")
        self.preset_combo.setMinimumWidth(360)
        self.preset_combo.addItem("Custom")
        for k in E.PRESETS:
            self.preset_combo.addItem(k)
        self.preset_combo.activated.connect(self.on_preset)
        hdr.addWidget(self.preset_combo)
        hdr.addSpacing(6)
        self.start_btn = Pill("START QUEUE", "lime", h=44, spacing=3.0, size=11.5)
        self.start_btn.setMinimumWidth(220)
        self.start_btn.clicked.connect(self.toggle_queue)
        hdr.addWidget(self.start_btn)
        hdr.addSpacing(6)
        self.view_seg = Segmented(["Simple", "Detailed"])
        self.view_seg.changed.connect(self.set_view)
        hdr.addWidget(self.view_seg)
        root.addLayout(hdr)

        # ---- step cards ----
        cards = QHBoxLayout()
        cards.setSpacing(14)
        # 1 source
        c1 = Card(1, "Choose your SDR folder")
        self.add_files_link = LinkButton("Add files")
        self.add_files_link.clicked.connect(self.add_files)
        c1.header_right.addWidget(self.add_files_link)
        self.src_field = PathField("Click to choose a folder of SDR videos…")
        self.src_field.clicked.connect(self.choose_source)
        row = QHBoxLayout()
        row.addWidget(self.src_field, 1)
        b = Pill("Browse", "cyan", h=34)
        b.clicked.connect(self.choose_source)
        row.addWidget(b)
        c1.body.addLayout(row)
        row = QHBoxLayout()
        self.recursive_t = Toggle("Include subfolders", tip="Also look inside every subfolder.")
        self.recursive_t.toggled.connect(lambda _: self.rescan())
        row.addWidget(self.recursive_t)
        row.addStretch(1)
        self.src_status = Caption("No folder chosen")
        row.addWidget(self.src_status)
        c1.body.addLayout(row)
        cards.addWidget(c1, 1)
        # 2 output
        c2 = Card(2, "Where to save")
        self.reset_out_link = LinkButton("Use default")
        self.reset_out_link.setToolTip("Save into a “SI_4K_HDR” folder inside the source folder.")
        self.reset_out_link.clicked.connect(self.reset_output)
        c2.header_right.addWidget(self.reset_out_link)
        self.out_field = PathField("Defaults to <source>\\SI_4K_HDR")
        self.out_field.clicked.connect(self.choose_output)
        row = QHBoxLayout()
        row.addWidget(self.out_field, 1)
        b = Pill("Change", "ghost", h=34)
        b.clicked.connect(self.choose_output)
        row.addWidget(b)
        c2.body.addLayout(row)
        row = QHBoxLayout()
        self.skip_t = Toggle("Skip finished files", True, tip="Don't re-encode a file whose output already exists.")
        self.skip_t.toggled.connect(self.on_control)
        self.open_t = Toggle("Open folder when done", True)
        row.addWidget(self.skip_t)
        row.addSpacing(10)
        row.addWidget(self.open_t)
        row.addStretch(1)
        c2.body.addLayout(row)
        cards.addWidget(c2, 1)
        # 3 look
        c3 = Card(3, "Pick your HDR look")
        self.add_lut_link = LinkButton("+ Add LUT")
        self.add_lut_link.setToolTip("Add your own SDR→PQ .cube LUT")
        self.add_lut_link.clicked.connect(self.add_lut)
        c3.header_right.addWidget(self.add_lut_link)
        row = QHBoxLayout()
        self.lut_combo = SICombo("Look")
        self.lut_combo.currentIndexChanged.connect(self.on_lut_changed)
        row.addWidget(self.lut_combo, 1)
        c3.body.addLayout(row)
        row = QHBoxLayout()
        self.hdr_t = Toggle("HDR10 conversion", True,
                            tip="On: SDR → HDR10 (BT.2020 / PQ) through the LUT.\nOff: 4K SDR upscale only (BT.709).")
        self.hdr_t.toggled.connect(self.on_control)
        row.addWidget(self.hdr_t)
        row.addStretch(1)
        self.lut_blurb = Caption("")
        row.addWidget(self.lut_blurb)
        c3.body.addLayout(row)
        cards.addWidget(c3, 1)
        self.cards = (c1, c2, c3)
        root.addLayout(cards)

        # ---- main displays ----
        mid = QHBoxLayout()
        mid.setSpacing(14)
        left = Display()
        top = QHBoxLayout()
        t = Caption("Queue", 11, C_TEXT, QFont.Weight.DemiBold)
        top.addWidget(t)
        self.queue_summary = Caption("Drop a folder or videos anywhere on this window")
        top.addWidget(self.queue_summary)
        top.addStretch(1)
        for txt, fn in (("All", lambda: self.check_all(True)), ("None", lambda: self.check_all(False)),
                        ("Reset status", self.reset_status), ("Clear", self.clear_queue)):
            lb = LinkButton(txt)
            lb.clicked.connect(fn)
            top.addWidget(lb)
            top.addSpacing(8)
        left.lay.addLayout(top)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["", "File", "Source", "FPS", "Length", "Output", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(COL_FILE, QHeaderView.ResizeMode.Stretch)
        for c, w in ((COL_CHK, 34), (COL_SRC, 100), (COL_FPS, 56), (COL_LEN, 70), (COL_OUT, 100), (COL_STATUS, 150)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(c, w)
        self.table.setItemDelegateForColumn(COL_STATUS, ProgressDelegate(self.table))
        self.table.itemSelectionChanged.connect(lambda: self.preview_timer.start())
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        self.table.setStyleSheet(f"""
            QTableWidget {{ background: transparent; color:{C_TEXT.name()}; border:none;
                            font: 9.5pt '{FONT}'; selection-background-color: rgba(79,214,242,40);
                            selection-color: white; alternate-background-color: rgba(255,255,255,6); }}
            QTableWidget::item {{ padding-left:6px; border-bottom:1px solid rgba(255,255,255,10); }}
            QHeaderView {{ background: transparent; border:none; }}
            QHeaderView::section {{ background: transparent; color:{C_MUTED.name()}; border:none;
                            border-bottom:1px solid rgba(255,255,255,25); font: 600 8.5pt '{FONT}';
                            padding:4px 6px; text-align:left; }}
            QScrollBar:vertical {{ background: transparent; width:10px; margin:2px; }}
            QScrollBar::handle:vertical {{ background:#3e3d72; border-radius:4px; min-height:30px; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ height:0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
            QTableWidget QTableCornerButton::section {{ background: transparent; border:none; }}
            QCheckBox, QTableWidget::indicator {{ width:16px; height:16px; }}
            QTableWidget::indicator:unchecked {{ border:1.5px solid #5a5a90; border-radius:4px; background:#15142c; }}
            QTableWidget::indicator:checked {{ border:1.5px solid {C_CYAN.name()}; border-radius:4px;
                            background:{C_CYAN2.name()}; }}
        """)
        self.table.setAlternatingRowColors(True)
        left.lay.addWidget(self.table, 1)
        # speed strip
        strip = QHBoxLayout()
        strip.setSpacing(16)
        self.graph = SpeedGraph()
        strip.addWidget(self.graph, 1)
        rd = QGridLayout()
        rd.setHorizontalSpacing(18)
        rd.setVerticalSpacing(2)
        self.r_progress = Readout("File progress", "--", C_TEXT, 26)
        self.r_speed = Readout("Speed", "--", C_BLUE.lighter(130), 26)
        self.r_eta = Readout("Time left (file)", "--", C_TEXT, 18)
        self.r_qeta = Readout("Time left (queue)", "--", C_CYAN, 18)
        self.r_size = Readout("Output size", "--", C_TEXT, 18)
        self.r_count = Readout("Queue", "--", C_TEXT, 18)
        rd.addWidget(self.r_progress, 0, 0)
        rd.addWidget(self.r_speed, 0, 1)
        rd.addWidget(self.r_eta, 1, 0)
        rd.addWidget(self.r_qeta, 1, 1)
        rd.addWidget(self.r_size, 2, 0)
        rd.addWidget(self.r_count, 2, 1)
        rdw = QWidget()
        rdw.setLayout(rd)
        rdw.setFixedWidth(300)
        strip.addWidget(rdw)
        sw = QWidget()
        sw.setLayout(strip)
        sw.setFixedHeight(170)
        left.lay.addWidget(sw)
        mid.addWidget(left, 62)

        right = Display()
        rt = QHBoxLayout()
        self.right_title = Caption("Preview", 11, C_TEXT, QFont.Weight.DemiBold)
        rt.addWidget(self.right_title)
        rt.addStretch(1)
        self.right_seg = Segmented(["Preview", "LUT curve", "Surround", "Command", "Log"], small=True)
        self.right_seg.changed.connect(self.on_right_tab)
        rt.addWidget(self.right_seg)
        self.right_hdr = rt
        right.lay.addLayout(rt)
        self.stack = QStackedWidget()
        self.preview = PreviewView()
        self.curve = LutCurve()
        self.cmd_view = QPlainTextEdit()
        self.log_view = QPlainTextEdit()
        for v in (self.cmd_view, self.log_view):
            v.setReadOnly(True)
            v.setStyleSheet(f"QPlainTextEdit{{background:rgba(0,0,0,70);color:#bfe9f7;border:1px solid #2e2d5a;"
                            f"border-radius:8px;font: 8.5pt 'Cascadia Mono','Consolas';padding:6px}}")
        self.log_view.setMaximumBlockCount(3000)
        cmdw = QWidget()
        cl = QVBoxLayout(cmdw)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(Caption("The exact FFmpeg command for the selected file with the current settings:"))
        cl.addWidget(self.cmd_view, 1)
        cb = QHBoxLayout()
        cb.addStretch(1)
        copy = Pill("Copy command", "ghost", h=30, size=9)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.cmd_view.toPlainText()))
        cb.addWidget(copy)
        cl.addLayout(cb)
        self.surround = SurroundView()
        for w in (self.preview, self.curve, cmdw, self.log_view, self.surround):
            self.stack.addWidget(w)
        right.lay.addWidget(self.stack, 1)
        self.geom_line = Caption("", 8.5, C_MUTED)
        self.geom_line.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right.lay.addWidget(self.geom_line)
        mid.addWidget(right, 38)
        root.addLayout(mid, 1)

        # ---- controls: VIDEO + AUDIO sections ----
        sections = QHBoxLayout()
        sections.setSpacing(10)
        vsec = Section("VIDEO", "upscale  ·  clean-up  ·  encode", C_CYAN)
        asec = Section("AUDIO", "level  ·  noise  ·  surround", C_PINK)
        self.vsec, self.asec = vsec, asec

        # video: knobs + options
        vrow = QHBoxLayout()
        vrow.setSpacing(4)
        self.k_quality = Knob("Quality", 10, 40, self.s.quality, 1, big=True,
                              fmt=lambda v: f"CQ {v:.0f}" + ("  ·  best" if v <= 14 else "  ·  great" if v <= 18
                                                             else "  ·  good" if v <= 23 else "  ·  small"),
                              tip="Constant quality (CQ for NVENC, CRF for x265). Lower = better and bigger.\n"
                                  "16 is visually lossless for YouTube 4K. AV1: try 22-26.")
        self.k_sharpen = Knob("Sharpen", 0, 1, self.s.sharpen, 0.05, big=True, accent=C_BLUE,
                              fmt=lambda v: "Off" if v < 0.01 else f"{v * 100:.0f}%",
                              tip="Contrast Adaptive Sharpening after the upscale. Restores crispness\n"
                                  "without halos. 25-40% suits most upscales.")
        self.k_denoise = Knob("Denoise", 0, 10, self.s.denoise, 0.5, big=True, accent=C_PURPLE,
                              fmt=lambda v: "Off" if v < 0.05 else f"{v:.1f}  ·  " + (
                                  "light" if v <= 2.5 else "medium" if v <= 5.5 else "strong"),
                              tip="hqdn3d spatial+temporal denoise before scaling, so noise isn't\n"
                                  "upscaled and sharpened. 1-3 for clean footage, 5+ for old video.")
        self.k_blur = Knob("Motion blur", 0, 1, self.s.motion_blur, 0.05, big=True, accent=C_PINK,
                           fmt=lambda v: "Off" if v < 0.01 else f"{v * 100:.0f}%  ·  " + (
                               "subtle" if v <= 0.25 else "natural" if v <= 0.55 else "film" if v <= 0.8
                               else "heavy"),
                           tip="Real motion blur, like a slower camera shutter: each output frame is built from\n"
                               "4 sub-frames along the motion and blended, so moving things smear in the\n"
                               "direction they move while still areas stay sharp. 100% = 360° shutter.\n"
                               "With Interpolate = Motion the sub-frames are motion-compensated (best, slow);\n"
                               "Blend makes them by cross-fading (fast, can ghost). The Preview shows it.")
        for k in (self.k_quality, self.k_sharpen, self.k_denoise, self.k_blur):
            k.valueChanged.connect(self.on_control)
            vrow.addWidget(k)
        vrow.addSpacing(14)

        def make_grid():
            g = QGridLayout()
            g.setHorizontalSpacing(10)
            g.setVerticalSpacing(8)
            return g

        def seg_row(g, r, c, label, seg):
            lab = Caption(label, 8.5, C_MUTED, QFont.Weight.DemiBold)
            g.addWidget(lab, r, c * 2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            g.addWidget(seg, r, c * 2 + 1, Qt.AlignmentFlag.AlignLeft)
            seg.changed.connect(self.on_control)

        vgrid = make_grid()
        self.seg_res = Segmented(list(E.RESOLUTIONS), tips={
            "4K UHD": "3840×2160 — YouTube gives 4K uploads its best (VP9/AV1) encode.",
            "Source": "Keep the source resolution (HDR / clean-up only)."})
        self.seg_frame = Segmented(E.FRAMING, tips={
            "Fit": "Scale to fit inside the frame, keep the shape (e.g. 4:3 stays 4:3).",
            "Pad 16:9": "Fit, then add black bars so every file is exactly 3840×2160.",
            "Crop fill": "Scale up to fill the whole frame and crop the overflow."})
        self.seg_scaler = Segmented(E.SCALERS, tips={
            "Lanczos": "Lanczos-3 with accurate rounding and full chroma, in 16-bit RGB. Sharp, the classic choice.",
            "Spline": "Spline-36. Slightly softer than Lanczos with less ringing on hard edges.",
            "GPU EWA": "libplacebo EWA Lanczos-sharp on the GPU (Vulkan). Highest-quality\n"
                       "upscaler here: round-kernel resampling, minimal aliasing and ringing."})
        self.seg_enc = Segmented(E.ENCODERS, tips={
            "NVENC HEVC": "NVIDIA HEVC Main10, p7 + multipass + lookahead + AQ. Fast and excellent.",
            "NVENC AV1": "NVIDIA AV1 10-bit (RTX 40/50). Smaller files at the same quality.",
            "Apple HEVC": "Apple's hardware HEVC Main10 encoder (VideoToolbox). Fast, with HDR10 colour flags.",
            "x265 CPU": "libx265 Main10 with full HDR10 mastering-display metadata. Slowest, archival."})
        self.seg_fps = Segmented(E.FPS_OPTS, tips={
            "Source": "Keep the original frame rate.",
            "30": "Convert to 30 fps (29.97 for NTSC sources).",
            "60": "Convert to 60 fps (59.94 for NTSC sources). New in-between frames are made\n"
                  "with the Interpolate method — Motion gives true smooth motion."})
        self.seg_interp = Segmented(E.INTERP, tips={
            "Motion": "Motion-compensated interpolation: estimates how every block moves between frames\n"
                      "and draws new frames along those paths (bidirectional search, overlapped blocks,\n"
                      "scene-cut detection so cuts are never morphed). Smoothest result, but CPU-heavy:\n"
                      "roughly 0.4× realtime for SD and 0.07× for 1080p sources.",
            "Blend": "Cross-fade neighbouring frames. Very fast, but fast motion can look doubled.",
            "Repeat": "Repeat frames (no new images). Fastest; motion cadence stays as it was."})
        seg_row(vgrid, 0, 0, "Resolution", self.seg_res)
        seg_row(vgrid, 1, 0, "Framing", self.seg_frame)
        seg_row(vgrid, 2, 0, "Scaler", self.seg_scaler)
        seg_row(vgrid, 0, 1, "Encoder", self.seg_enc)
        seg_row(vgrid, 1, 1, "Frame rate", self.seg_fps)
        seg_row(vgrid, 2, 1, "Interpolate", self.seg_interp)
        vrow.addLayout(vgrid)
        vrow.addStretch(1)
        vsec.lay.addLayout(vrow)

        # video: detailed
        self.detail_v = QWidget()
        dl = QHBoxLayout(self.detail_v)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(0)
        dtag = Caption("DETAILED", 8, C_DIM, QFont.Weight.Bold)
        dl.addWidget(dtag)
        dl.addSpacing(12)
        self.k_preset = Knob("NVENC preset", 1, 7, self.s.nv_preset, 1,
                             fmt=lambda v: f"p{v:.0f}  ·  " + ("fastest" if v <= 2 else "fast" if v <= 4
                                                              else "slow" if v <= 6 else "best"),
                             tip="p7 = slowest / best quality per bit.")
        self.k_cll = Knob("MaxCLL", 400, 4000, self.s.max_cll, 100, accent=C_ORANGE,
                          fmt=lambda v: f"{v:.0f} nits", tip="x265 only: content light level written to the HDR10 SEI.")
        self.k_fall = Knob("MaxFALL", 100, 1000, self.s.max_fall, 50, accent=C_ORANGE,
                           fmt=lambda v: f"{v:.0f} nits", tip="x265 only: frame-average light level.")
        for k in (self.k_preset, self.k_cll, self.k_fall):
            k.valueChanged.connect(self.on_control)
            dl.addWidget(k)
        xv = QVBoxLayout()
        xv.addStretch(1)
        xv.addWidget(Caption("x265 preset", 8.5, C_MUTED, QFont.Weight.DemiBold))
        self.seg_x265 = Segmented(["medium", "slow", "slower"], small=True)
        self.seg_x265.changed.connect(self.on_control)
        xv.addWidget(self.seg_x265)
        xv.addStretch(1)
        dl.addSpacing(16)
        dl.addLayout(xv)
        dl.addStretch(1)
        vsec.lay.addWidget(self.detail_v)

        # audio: options
        agrid = make_grid()
        self.seg_loud = Segmented(E.LOUDNESS, small=True, tips={
            "Off": "Leave the level alone.",
            "Normalize": "Peak normalise: measure the loudest sample, then raise or lower the whole track\n"
                         "so it peaks at -1 dBFS. One fixed gain — dynamics are untouched.",
            "-14": "-14 LUFS, true peak -1 dB: YouTube / Spotify playback level.",
            "-16": "-16 LUFS, true peak -1.5 dB: web and podcast standard (your normalize script).",
            "-23": "-23 LUFS: EBU R128 broadcast."})
        self.seg_adn = Segmented(E.AUDIO_DENOISE, small=True, tips={
            "Off": "No audio noise reduction.",
            "Light": "afftdn, 8 dB: hiss and room tone.",
            "Medium": "afftdn, 14 dB: fans, HVAC, camera hum.",
            "Strong": "afftdn, 22 dB: heavy noise (may sound processed)."})
        self.seg_sur = Segmented(E.SURROUND, small=True, tips={
            "Stereo": "Keep the original channel layout.",
            "5.1": "Upmix stereo to 5.1 with FFmpeg's spatial surround upmixer (AAC 5.1, 512 kb/s+).",
            "5.1 Hall": "Your SurroundHall chain: normalise, upmix, compress and lift the fronts, enhance\n"
                        "dialogue in the centre, double the LFE, and widen and delay the rears into a hall."})
        seg_row(agrid, 0, 0, "Loudness", self.seg_loud)
        seg_row(agrid, 1, 0, "Noise", self.seg_adn)
        seg_row(agrid, 2, 0, "Surround", self.seg_sur)
        self.audio_t = Toggle("Copy as-is", tip="Off: AAC 48 kHz (YouTube's preferred). On: pass the original\n"
                                                "audio through untouched (only when no audio processing is on).")
        self.audio_t.toggled.connect(self.on_control)
        agrid.addWidget(Caption("Output", 8.5, C_MUTED, QFont.Weight.DemiBold), 3, 0,
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        orow = QHBoxLayout()
        orow.setSpacing(10)
        orow.addWidget(self.audio_t)
        orow.addStretch(1)
        self.viz_btn = Pill("See it  ›", "ghost", h=26, size=8.5)
        self.viz_btn.setToolTip("Open the Surround view: see where each mode puts the sound in the room.")
        self.viz_btn.clicked.connect(lambda: self.right_seg.set_current("Surround", emit=True))
        orow.addWidget(self.viz_btn)
        agrid.addLayout(orow, 3, 1)
        arow = QHBoxLayout()
        arow.addLayout(agrid)
        arow.addStretch(1)
        asec.lay.addLayout(arow)

        # audio: detailed
        self.detail_a = QWidget()
        da = QHBoxLayout(self.detail_a)
        da.setContentsMargins(0, 0, 0, 0)
        da.setSpacing(0)
        da.addWidget(Caption("DETAILED", 8, C_DIM, QFont.Weight.Bold))
        da.addSpacing(12)
        self.k_audio = Knob("AAC bitrate", 128, 512, self.s.audio_kbps, 32, accent=C_GREEN,
                            fmt=lambda v: f"{v:.0f} kb/s", tip="YouTube recommends 384 kb/s for stereo.\n"
                                                               "5.1 output always uses at least 512 kb/s.")
        self.k_audio.valueChanged.connect(self.on_control)
        da.addWidget(self.k_audio)
        da.addStretch(1)
        asec.lay.addWidget(self.detail_a)

        sections.addWidget(vsec, 64)
        sections.addWidget(asec, 36)
        root.addLayout(sections)
        self.detail = self.detail_v   # kept for older code paths

        # ---- footer ----
        foot = QHBoxLayout()
        fv = QVBoxLayout()
        fv.setSpacing(1)
        self.status_line = Caption("", 9, C_TEXT, QFont.Weight.DemiBold)
        self.caps_line = Caption("", 8.5, C_MUTED)
        fv.addWidget(self.status_line)
        fv.addWidget(self.caps_line)
        foot.addLayout(fv, 1)
        self.skip_btn = Pill("Skip file", "ghost", h=34, size=9.5)
        self.skip_btn.clicked.connect(self.skip_current)
        self.skip_btn.setEnabled(False)
        self.open_btn = Pill("Open output folder", "cyan", h=34, size=9.5)
        self.open_btn.clicked.connect(self.open_output)
        self.ff_btn = Pill("FFmpeg…", "purple", h=34, size=9.5)
        self.ff_btn.clicked.connect(self.locate_ffmpeg)
        self.upd_btn = Pill("Updates", "ghost", h=34, size=9.5)
        self.upd_btn.setMinimumWidth(150)
        self.upd_btn.setToolTip("Check GitHub for a new version of this app and a newer FFmpeg build.")
        self.upd_btn.clicked.connect(lambda: self.open_updates())
        self.reg_btn = Pill("Register", "ghost", h=34, size=9.5)
        self.reg_btn.clicked.connect(self.open_register)
        self.refresh_register()
        for b in (self.skip_btn, self.open_btn, self.ff_btn, self.upd_btn, self.reg_btn):
            foot.addWidget(b)
        root.addLayout(foot)

    # ---------------- view / settings plumbing ----------------
    def set_view(self, v):
        v = v if v in ("Simple", "Detailed") else "Simple"
        self.view_seg.set_current(v)
        self.detail_v.setVisible(v == "Detailed")
        self.detail_a.setVisible(v == "Detailed")
        opts = ["Preview", "LUT curve", "Surround", "Command", "Log"] if v == "Detailed" else \
            ["Preview", "LUT curve", "Surround", "Log"]
        cur = self.right_seg.current if self.right_seg.current in opts else "Preview"
        new = Segmented(opts, cur, small=True)
        new.changed.connect(self.on_right_tab)
        self.right_hdr.replaceWidget(self.right_seg, new)
        self.right_seg.deleteLater()
        self.right_seg = new
        self.on_right_tab(cur)
        self.qs.setValue("view", v)

    def on_right_tab(self, t):
        idx = {"Preview": 0, "LUT curve": 1, "Command": 2, "Log": 3, "Surround": 4}[t]
        self.stack.setCurrentIndex(idx)
        self.right_title.setText(t)
        if t == "Command":
            self.update_command_view()
        if t == "Surround":
            self.schedule_analysis(0)

    def apply_settings_to_ui(self):
        self._applying = True
        s = self.s
        self.k_quality.setValue(s.quality, False)
        self.k_sharpen.setValue(s.sharpen, False)
        self.k_denoise.setValue(s.denoise, False)
        self.k_blur.setValue(s.motion_blur, False)
        self.k_preset.setValue(s.nv_preset, False)
        self.k_audio.setValue(s.audio_kbps, False)
        self.k_cll.setValue(s.max_cll, False)
        self.k_fall.setValue(s.max_fall, False)
        self.seg_res.set_current(s.resolution)
        self.seg_frame.set_current(s.framing)
        self.seg_scaler.set_current(s.scaler)
        self.seg_enc.set_current(s.encoder)
        self.seg_fps.set_current(s.fps)
        self.seg_interp.set_current(s.interp)
        self.seg_x265.set_current(s.x265_preset)
        self.seg_loud.set_current(s.audio_norm)
        self.seg_adn.set_current(s.audio_denoise)
        self.seg_sur.set_current(s.surround)
        self.hdr_t.setChecked(s.hdr)
        self.audio_t.setChecked(s.audio_copy)
        self.skip_t.setChecked(s.skip_existing)
        self._applying = False
        self.sync_preset_combo()
        self.refresh_dependent()

    def read_ui(self):
        s = self.s
        s.quality = int(self.k_quality.value())
        s.sharpen = float(self.k_sharpen.value())
        s.denoise = float(self.k_denoise.value())
        s.motion_blur = round(float(self.k_blur.value()), 2)
        s.nv_preset = int(self.k_preset.value())
        s.audio_kbps = int(self.k_audio.value())
        s.max_cll = int(self.k_cll.value())
        s.max_fall = int(self.k_fall.value())
        s.resolution = self.seg_res.current
        s.framing = self.seg_frame.current
        s.scaler = self.seg_scaler.current
        s.encoder = self.seg_enc.current
        s.fps = self.seg_fps.current
        s.interp = self.seg_interp.current
        s.x265_preset = self.seg_x265.current
        s.audio_norm = self.seg_loud.current
        s.audio_denoise = self.seg_adn.current
        s.surround = self.seg_sur.current
        s.hdr = self.hdr_t.isChecked()
        s.audio_copy = self.audio_t.isChecked()
        s.skip_existing = self.skip_t.isChecked()

    def on_control(self, *_):
        if self._applying:
            return
        self.read_ui()
        self.qs.setValue("settings", json.dumps(self.s.to_dict()))
        self.sync_preset_combo()
        self.refresh_dependent()
        self.preview_timer.start()

    def sync_preset_combo(self):
        d = self.s.to_dict()
        match = 0
        for i, (name, pd) in enumerate(E.PRESETS.items(), start=1):
            if all(d.get(k) == v for k, v in pd.items()):
                match = i
                break
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(match)
        self.preset_combo.blockSignals(False)
        self.preset_combo.update()

    def on_preset(self, idx):
        if idx <= 0:
            return
        name = self.preset_combo.itemText(idx)
        for k, v in E.PRESETS[name].items():
            setattr(self.s, k, v)
        # fall back if the preset asks for something this machine can't do
        if self.s.encoder in self.seg_enc.disabled or self.s.encoder not in E.ENCODERS:
            self.s.encoder = next((e for e in E.ENCODERS if e not in self.seg_enc.disabled), "x265 CPU")
        if self.s.scaler in self.seg_scaler.disabled:
            self.s.scaler = "Lanczos"
        self.apply_settings_to_ui()
        self.qs.setValue("settings", json.dumps(self.s.to_dict()))
        self.preview_timer.start()

    def refresh_dependent(self):
        s = self.s
        x265 = s.encoder == "x265 CPU"
        self.k_preset.setEnabled(s.encoder.startswith("NVENC"))
        self.seg_x265.setEnabled(x265)
        self.k_cll.setEnabled(x265 and s.hdr)
        self.k_fall.setEnabled(x265 and s.hdr)
        proc = E.audio_processing(s)
        self.audio_t.setEnabled(not proc)
        self.k_audio.setEnabled(proc or not s.audio_copy)
        self.seg_frame.setEnabled(s.resolution != "Source")
        self.lut_combo.setEnabled(s.hdr)
        self.cards[2].active = s.hdr
        self.cards[2].update()
        self.update_out_column()
        self.update_command_view()
        self.update_geom_line()
        self.update_curve()

    # ---------------- LUTs ----------------
    def load_luts(self, select_path=None):
        self.luts = E.find_luts(self.extra_luts)
        self.lut_combo.blockSignals(True)
        self.lut_combo.clear()
        for l in self.luts:
            label = l.name + (f"   ·   {l.peak_nits:.0f} nits" if l.curve else "   ·   invalid")
            self.lut_combo.addItem(label, l.path)
        want = select_path or self.qs.value("lut", "")
        idx = next((i for i, l in enumerate(self.luts)
                    if os.path.normcase(l.path) == os.path.normcase(want or "")
                    or os.path.basename(l.path).lower() == os.path.basename(want or "").lower()), 0)
        self.lut_combo.setCurrentIndex(idx)
        self.lut_combo.blockSignals(False)
        self.on_lut_changed(idx)

    def current_lut(self) -> E.LutInfo | None:
        i = self.lut_combo.currentIndex()
        return self.luts[i] if 0 <= i < len(self.luts) else None

    def on_lut_changed(self, _):
        l = self.current_lut()
        if l:
            self.qs.setValue("lut", l.path)
            self.lut_blurb.setText(l.blurb if not l.error else l.error)
            self.lut_blurb.setToolTip(f"{l.title}\n{l.path}\n{l.size}³ grid")
        self.refresh_dependent()
        self.preview_timer.start()

    def update_curve(self):
        self.curve.set_luts(self.luts, self.current_lut())

    def add_lut(self):
        path, _ = QFileDialog.getOpenFileName(self, "Add a .cube LUT (SDR BT.709 → HDR10 PQ)", "",
                                              "Cube LUT (*.cube)")
        if not path:
            return
        info = E.load_lut(path)
        if info.error:
            QMessageBox.warning(self, APP_NAME, f"That LUT can't be used:\n{info.error}")
            return
        if path not in self.extra_luts:
            self.extra_luts.append(path)
            self.qs.setValue("extra_luts", json.dumps(self.extra_luts))
        self.load_luts(path)

    # ---------------- capabilities ----------------
    def on_caps(self, cap: E.Capabilities):
        self.caps = cap
        dis = []
        if not cap.nvenc_hevc:
            dis.append("NVENC HEVC")
        if not cap.nvenc_av1:
            dis.append("NVENC AV1")
        if not cap.vt_hevc:
            dis.append("Apple HEVC")
        if not cap.x265:
            dis.append("x265 CPU")
        self.seg_enc.set_disabled(dis)
        self.seg_scaler.set_disabled([] if cap.libplacebo else ["GPU EWA"])
        changed = False
        if self.s.encoder in dis or self.s.encoder not in E.ENCODERS:
            self.s.encoder = next((e for e in E.ENCODERS if e not in dis), "x265 CPU")
            changed = True
        if self.s.scaler == "GPU EWA" and not cap.libplacebo:
            self.s.scaler = "Lanczos"
            changed = True
        if changed:
            self.apply_settings_to_ui()
        ok = lambda b: "✓" if b else "✗"
        hw = (f"Apple HEVC {ok(cap.vt_hevc)}" if E.IS_MAC
              else f"NVENC HEVC {ok(cap.nvenc_hevc)}   AV1 {ok(cap.nvenc_av1)}")
        self.caps_line.setText(
            f"FFmpeg {cap.version[:24]}   ·   {hw}   ·   "
            f"x265 {ok(cap.x265)}   ·   GPU EWA scaler {ok(cap.libplacebo)}"
            + (f"   ·   {cap.gpu_name}" if cap.gpu_name else ""))
        self.caps_line.setToolTip(self.ffmpeg or "")
        self.status_line.setText("Ready." if self.infos else "Ready. Choose a folder of SDR videos to begin.")
        self.status_line.setStyleSheet(f"color:{C_TEXT.name()}")
        if not self._auto_checked and self.qs.value("auto_update", "true") == "true":
            self._auto_checked = True
            QTimer.singleShot(1500, self.auto_check)

    def locate_ffmpeg(self):
        if E.IS_MAC:
            path, _ = QFileDialog.getOpenFileName(self, "Locate ffmpeg", "", "All files (*)")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Locate ffmpeg.exe", "", "ffmpeg.exe (ffmpeg.exe);;All (*.*)")
        if not path:
            return
        self.ffmpeg, self.ffprobe = E.find_ffmpeg(path)
        self.qs.setValue("ffmpeg", path)
        self.status_line.setText("Checking FFmpeg, NVENC and GPU scaler…")
        self.cap_worker = CapWorker(self.ffmpeg)
        self.cap_worker.done.connect(self.on_caps)
        self.cap_worker.start()
        if self.infos:
            self.rescan()

    # ---------------- source / output ----------------
    def restore_paths(self):
        self.recursive_t.blockSignals(True)
        self.recursive_t.setChecked(self.qs.value("recursive", "false") == "true")
        self.recursive_t.blockSignals(False)
        self.open_t.setChecked(self.qs.value("open_done", "true") == "true")
        self.open_t.toggled.connect(lambda v: self.qs.setValue("open_done", "true" if v else "false"))
        out = self.qs.value("output", "")
        if out:
            self.out_field.set_path(out)
        src = self.qs.value("source", "")
        if src and os.path.isdir(src):
            self.src_field.set_path(src)
            QTimer.singleShot(200, self.rescan)

    def output_dir(self):
        if self.out_field.path:
            return self.out_field.path
        if self.src_field.path:
            return os.path.join(self.src_field.path, "SI_4K_HDR")
        if self.infos:
            return os.path.join(os.path.dirname(self.infos[0].path), "SI_4K_HDR")
        return ""

    def choose_source(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a folder of SDR videos",
                                             self.src_field.path or os.path.expanduser("~"))
        if d:
            self.set_source(d)

    def set_source(self, d):
        self.src_field.set_path(os.path.normpath(d))
        self.qs.setValue("source", self.src_field.path)
        self.rescan()

    def choose_output(self):
        d = QFileDialog.getExistingDirectory(self, "Save the 4K HDR files to…", self.output_dir() or os.path.expanduser("~"))
        if d:
            self.out_field.set_path(os.path.normpath(d))
            self.qs.setValue("output", self.out_field.path)
            self.update_out_column()

    def reset_output(self):
        self.out_field.set_path("")
        self.qs.setValue("output", "")
        self.update_out_column()

    def rescan(self):
        if self.is_running():
            return
        self.qs.setValue("recursive", "true" if self.recursive_t.isChecked() else "false")
        d = self.src_field.path
        if not d or not os.path.isdir(d):
            return
        files = E.scan_folder(d, self.recursive_t.isChecked(), exclude_dir=self.output_dir())
        self.clear_queue()
        self.add_paths(files)
        if not files:
            self.src_status.setText("No videos found in this folder")

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Add SDR videos", self.src_field.path or "",
            "Video (" + " ".join("*" + e for e in sorted(E.VIDEO_EXTS)) + ");;All files (*.*)")
        if files:
            self.add_paths(files)

    def add_paths(self, paths):
        known = {os.path.normcase(i.path) for i in self.infos}
        paths = [p for p in paths if os.path.normcase(p) not in known]
        if not paths:
            return
        start = len(self.infos)
        for pth in paths:
            self.infos.append(E.MediaInfo(path=pth))
            r = self.table.rowCount()
            self.table.insertRow(r)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(r, COL_CHK, chk)
            name = QTableWidgetItem(os.path.basename(pth))
            name.setToolTip(pth)
            self.table.setItem(r, COL_FILE, name)
            for c in (COL_SRC, COL_FPS, COL_LEN, COL_OUT):
                it = QTableWidgetItem("…")
                it.setForeground(C_MUTED)
                self.table.setItem(r, c, it)
            self.set_status(r, "Probing…", "wait")
        if self.probe_worker and self.probe_worker.isRunning():
            self.probe_worker.cancel = True
            self.probe_worker.wait(2000)
        self.probe_worker = ProbeWorker(self.ffprobe, paths, start)
        self.probe_worker.one.connect(self.on_probed)
        self.probe_worker.finished_all.connect(self.update_summary)
        self.probe_worker.start()
        self.update_summary()

    def on_probed(self, row, info: E.MediaInfo):
        if row >= len(self.infos) or os.path.normcase(self.infos[row].path) != os.path.normcase(info.path):
            return
        self.infos[row] = info
        if info.error:
            self.table.item(row, COL_SRC).setText("—")
            self.set_status(row, "Unreadable", "fail", tip=info.error)
            self.table.item(row, COL_CHK).setCheckState(Qt.CheckState.Unchecked)
        else:
            self.table.item(row, COL_SRC).setText(info.res_label)
            self.table.item(row, COL_SRC).setToolTip(
                f"{info.vcodec} · {info.pix_fmt}\nmatrix {info.color_space or '?'} · transfer "
                f"{info.color_transfer or '?'} · range {info.color_range or '?'}\naudio: {info.acodec or 'none'}")
            self.table.item(row, COL_FPS).setText(f"{info.fps:.3g}")
            self.table.item(row, COL_LEN).setText(E.fmt_time(info.duration))
            for c in (COL_SRC, COL_FPS, COL_LEN):
                self.table.item(row, c).setForeground(C_TEXT)
            if info.is_hdr:
                self.set_status(row, "Already HDR", "hdr",
                                tip="This file is already HDR (PQ/HLG). Converting it again through an SDR LUT\n"
                                    "would look wrong, so it's unticked. Tick it to upscale anyway.")
                self.table.item(row, COL_CHK).setCheckState(Qt.CheckState.Unchecked)
            else:
                self.set_status(row, "Ready", "wait")
        self.update_out_column(row)
        if self.table.currentRow() == -1 and row == 0:
            self.table.selectRow(0)

    def update_summary(self):
        n = len(self.infos)
        dur = sum(i.duration for i in self.infos)
        sel = len(self.checked_rows())
        txt = f"{n} video{'s' if n != 1 else ''}  ·  {E.fmt_time(dur)} total  ·  {sel} ticked"
        self.queue_summary.setText("   " + txt if n else "Drop a folder or videos anywhere on this window")
        self.src_status.setText(f"{n} video{'s' if n != 1 else ''} found" if n else "No folder chosen")
        self.r_count.set(f"{self.done_count} / {sel}" if n else "--")
        self.cards[0].active = n > 0
        self.cards[0].update()
        self.cards[1].active = bool(self.output_dir())
        self.cards[1].update()

    def update_out_column(self, only_row=None):
        rows = [only_row] if only_row is not None else range(len(self.infos))
        for r in rows:
            info = self.infos[r]
            it = self.table.item(r, COL_OUT)
            if not it:
                continue
            if not info.width:
                continue
            w, h, fw, fh, mode = E.plan_geometry(info, self.s)
            it.setText(f"{fw}x{fh}")
            it.setForeground(C_CYAN if (fw, fh) != (info.width, info.height) else C_TEXT)
            it.setToolTip(os.path.join(self.output_dir(), E.output_name(info.path, self.s, self.current_lut())))

    def checked_rows(self):
        return [r for r in range(self.table.rowCount())
                if self.table.item(r, COL_CHK) and self.table.item(r, COL_CHK).checkState() == Qt.CheckState.Checked]

    def check_all(self, on):
        for r in range(self.table.rowCount()):
            if self.infos[r].error and on:
                continue
            self.table.item(r, COL_CHK).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.update_summary()

    def reset_status(self):
        if self.is_running():
            return
        for r, info in enumerate(self.infos):
            if not info.error and info.width:
                self.set_status(r, "Already HDR" if info.is_hdr else "Ready", "hdr" if info.is_hdr else "wait")
        self.done_count = 0
        self.update_summary()

    def clear_queue(self):
        if self.is_running():
            return
        if self.probe_worker and self.probe_worker.isRunning():
            self.probe_worker.cancel = True
            self.probe_worker.wait(2000)
        self.infos.clear()
        self.table.setRowCount(0)
        self.done_count = 0
        self.preview.set_images(None, None, "", "")
        self.preview.set_message("Select a file in the queue to preview it")
        self.update_summary()

    def set_status(self, row, text, state, pct=0.0, tip=""):
        it = self.table.item(row, COL_STATUS)
        if not it:
            it = QTableWidgetItem()
            self.table.setItem(row, COL_STATUS, it)
        it.setText(text)
        it.setData(Qt.ItemDataRole.UserRole, {"state": state, "pct": pct})
        if tip:
            it.setToolTip(tip)

    def table_menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        info = self.infos[row]
        m = QMenu(self)
        m.setStyleSheet(f"QMenu{{background:#1f1e42;color:{C_TEXT.name()};border:1px solid {C_EDGE.name()};"
                        f"font: 9.5pt '{FONT}';padding:4px}}QMenu::item{{padding:6px 18px}}"
                        f"QMenu::item:selected{{background:#2f6f9a}}")
        a1 = m.addAction("Show source in Explorer")
        dst = os.path.join(self.output_dir(), E.output_name(info.path, self.s, self.current_lut()))
        a2 = m.addAction("Show output in Explorer")
        a2.setEnabled(os.path.exists(dst))
        a3 = m.addAction("Play output")
        a3.setEnabled(os.path.exists(dst))
        m.addSeparator()
        a4 = m.addAction("Remove from queue")
        a4.setEnabled(not self.is_running())
        act = m.exec(self.table.viewport().mapToGlobal(pos))
        if act == a1:
            QProcess.startDetached("explorer", ["/select,", os.path.normpath(info.path)])
        elif act == a2:
            QProcess.startDetached("explorer", ["/select,", os.path.normpath(dst)])
        elif act == a3:
            QDesktopServices.openUrl(QUrl.fromLocalFile(dst))
        elif act == a4:
            for r in sorted({i.row() for i in self.table.selectedIndexes()} | {row}, reverse=True):
                self.table.removeRow(r)
                del self.infos[r]
            self.update_summary()

    # ---------------- preview / command ----------------
    def selected_info(self):
        r = self.table.currentRow()
        if 0 <= r < len(self.infos) and self.infos[r].width:
            return self.infos[r]
        return None

    def lut_for_ffmpeg(self):
        """Copy the LUT into the work dir under a plain name so the filter
        string never needs Windows-path escaping."""
        l = self.current_lut()
        if not (self.s.hdr and l and not l.error):
            return None
        dst = os.path.join(self.workdir, "si_active.cube")
        try:
            if not (os.path.exists(dst) and getattr(self, "_lut_copied", None) == l.path):
                shutil.copyfile(l.path, dst)
                self._lut_copied = l.path
        except OSError:
            return None
        return "si_active.cube"

    def update_geom_line(self):
        info = self.selected_info()
        if not info:
            self.geom_line.setText("")
            return
        w, h, fw, fh, mode = E.plan_geometry(info, self.s)
        f = w / info.width if info.width else 1
        extra = {"pad": f"  +  bars to {fw}×{fh}", "crop": f"  →  crop to {fw}×{fh}", "fit": "", "none": ""}[mode]
        hdr = "HDR10 PQ · BT.2020" if self.s.hdr else "SDR · BT.709"
        blur, up = E.motion_applies(info, self.s)
        motion = ""
        if up or self.s.fps != "Source":
            how = {"Motion": "motion-interpolated", "Blend": "blended", "Repeat": "repeated"}[self.s.interp]                 if up else "converted"
            motion += f"   ·   {info.fps:.3g} → {E.out_fps(info, self.s):.3g} fps {how}"
        if blur:
            motion += f"   ·   motion blur {self.s.motion_blur * 100:.0f}%"
        self.geom_line.setText(f"{info.width}×{info.height}  →  {w}×{h}  ({f:.2f}×, {self.s.scaler}){extra}"
                               f"   ·   {hdr}   ·   {self.s.encoder}{motion}")

    def update_command_view(self):
        info = self.selected_info()
        if not info or not self.ffmpeg:
            self.cmd_view.setPlainText("Select a file to see its command." if self.ffmpeg else "FFmpeg not found.")
            return
        dst = os.path.join(self.output_dir(), E.output_name(info.path, self.s, self.current_lut()))
        cmd = E.build_command(self.ffmpeg, info, self.s, dst, self.lut_for_ffmpeg())
        cmd = [c for c in cmd]
        out = []
        for c in cmd:
            out.append(f'"{c}"' if (" " in c or "," in c or "(" in c) else c)
        self.cmd_view.setPlainText(" ".join(out).replace(" -", "\n  -") +
                                   f"\n\n(run from: {self.workdir})")

    # ---------------- surround analysis ----------------
    def schedule_analysis(self, delay=500):
        if self.stack.currentWidget() is self.surround:
            self.analysis_timer.start(delay)

    def _analysis_key(self, info):
        return (info.path, info.channels, self.s.audio_norm, self.s.audio_denoise)

    def run_analysis(self):
        sv = self.surround
        want = {"Stereo": "Stereo", "5.1": "5.1", "5.1 Hall": "5.1 Hall"}.get(self.s.surround, "5.1")
        if self.surround.mode != want and getattr(self, "_last_sur", None) != self.s.surround:
            sv.set_mode(want)
        self._last_sur = self.s.surround
        info = self.selected_info()
        if not self.ffmpeg:
            sv.clear("FFmpeg not found.")
            return
        if not info:
            sv.clear("Select a file to see what each surround mode does to its audio.")
            return
        if not info.has_audio:
            sv.clear("This file has no audio track.")
            return
        key = self._analysis_key(info)
        if key == self.analysis_key:
            return
        self.analysis_key = key
        if self.analysis_worker and self.analysis_worker.isRunning():
            self.analysis_worker.cancel = True
        excerpt = E.analysis_excerpt(info)
        cached = self.analysis_cache.get(key)
        sv.clear("")
        sv.excerpt = excerpt
        if cached and len(cached) == len(E.ANALYSIS_MODES):
            for m, res in cached.items():
                sv.set_result(m, res, excerpt)
            return
        self.analysis_req += 1
        req = self.analysis_req
        modes = [sv.mode] + [m for m in E.ANALYSIS_MODES if m != sv.mode]
        if info.channels > 2:   # multichannel source: upmix modes do not apply, still show the clean-up
            modes = [m for m in modes if m in ("Original", "Stereo")] + [m for m in modes if m not in ("Original", "Stereo")]
        st = E.Settings(**self.s.to_dict())
        w = AnalysisWorker(req, self.ffmpeg, info, st, modes, self.workdir)
        self.analysis_cache[key] = {}

        def got(rid, mode, res, key=key):
            self.analysis_cache.setdefault(key, {})[mode] = res
            if rid == self.analysis_req:
                sv.set_result(mode, res, excerpt)

        w.result.connect(got)
        def ended(w=w):
            if self.analysis_worker is w:
                self.analysis_worker = None
            w.deleteLater()

        w.finished.connect(ended)
        self.analysis_worker = w
        w.start()

    def render_preview(self):
        self.update_geom_line()
        self.update_command_view()
        self.schedule_analysis()
        info = self.selected_info()
        if not info or not self.ffmpeg:
            return
        for pr in self.preview_procs:
            if pr.state() != QProcess.ProcessState.NotRunning:
                pr.kill()
        self.preview_procs = []
        t = min(max(info.duration * 0.3, 0), max(info.duration - 0.5, 0))
        blur, up = E.motion_applies(info, self.s)
        motion_cost = (blur or up) and self.s.interp == "Motion"
        self.preview.set_message("Rendering motion preview… (a few seconds)" if motion_cost else "Rendering preview…")
        lut = self.lut_for_ffmpeg()
        stamp = str(int(time.time() * 1000))
        bpath = os.path.join(self.workdir, f"prev_b_{stamp}.png")
        apath = os.path.join(self.workdir, f"prev_a_{stamp}.png")
        pending = {"n": 2}

        def done(_code=None, _st=None):
            pending["n"] -= 1
            if pending["n"] > 0:
                return
            b = QPixmap(bpath) if os.path.exists(bpath) else None
            a = QPixmap(apath) if os.path.exists(apath) else None
            if not b or b.isNull():
                self.preview.set_images(None, None, "", "")
                self.preview.set_message("Couldn't decode a frame from this file.")
                return
            lab = (f"AFTER  ·  {self.current_lut().name.upper()}" if lut else "AFTER  ·  SHARPENED")
            if blur:
                lab += f"  ·  MOTION BLUR {self.s.motion_blur * 100:.0f}%"
            elif up:
                lab += f"  ·  NEW {E.out_fps(info, self.s):.0f} FPS FRAME"
            self.preview.set_images(b, a if a and not a.isNull() else None, lab,
                                    f"Frame at {E.fmt_time(t)}  ·  "
                                    + ("HDR grade tone-mapped for this SDR screen — drag the divider"
                                       if lut else "drag the divider to compare"))
            for pth in (bpath, apath):
                try:
                    os.remove(pth)
                except OSError:
                    pass

        no_sharp = E.Settings(**{**self.s.to_dict(), "sharpen": 0, "motion_blur": 0.0, "fps": "Source"})
        for cmd, out in ((E.preview_command(self.ffmpeg, info, no_sharp, None, bpath, t), bpath),
                         (E.preview_command(self.ffmpeg, info, self.s, lut, apath, t), apath)):
            pr = QProcess(self)
            pr.setWorkingDirectory(self.workdir)
            pr.finished.connect(done)
            pr.errorOccurred.connect(lambda *_: None)
            pr.start(cmd[0], cmd[1:])
            self.preview_procs.append(pr)

    # ---------------- queue execution ----------------
    def is_running(self):
        return getattr(self, "running", False) or self.proc is not None

    def toggle_queue(self):
        if self.is_running():
            self.stop_queue()
        else:
            self.start_queue()

    def start_queue(self):
        if not self.ffmpeg:
            QMessageBox.warning(self, APP_NAME, "FFmpeg wasn't found. Click “FFmpeg…” and point to " + ("ffmpeg." if E.IS_MAC else "ffmpeg.exe."))
            return
        rows = [r for r in self.checked_rows() if self.infos[r].width and not self.infos[r].error]
        if not rows:
            QMessageBox.information(self, APP_NAME, "Tick at least one readable video in the queue.")
            return
        if self.s.hdr:
            l = self.current_lut()
            if not l or l.error:
                QMessageBox.warning(self, APP_NAME, "The selected LUT is invalid. Pick another look.")
                return
        out = self.output_dir()
        try:
            os.makedirs(out, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Can't create the output folder:\n{out}\n\n{e}")
            return
        self._lut_copied = None
        self.running = True
        self.queue = rows
        self.done_count = 0
        self.stop_flag = False
        self.queue_start = time.time()
        self.results = {"done": 0, "fail": 0, "skip": 0}
        self.start_btn.setText("STOP")
        self.start_btn.set_style("red")
        self.skip_btn.setEnabled(True)
        for w in (self.seg_res, self.seg_frame, self.seg_scaler, self.seg_enc, self.seg_fps, self.hdr_t,
                  self.seg_interp, self.k_blur, self.lut_combo, self.preset_combo, self.recursive_t):
            w.setEnabled(False)
        keep_awake(True)
        self.log(f"=== Queue started  {time.strftime('%H:%M:%S')}  ·  {len(rows)} file(s)  ·  output: {out}")
        self.update_summary()
        self.next_job()

    def stop_queue(self):
        self.stop_flag = True
        if self.proc:
            self.proc.kill()
        elif self.running:
            QTimer.singleShot(0, self.finish_queue) if not self.queue else None

    def skip_current(self):
        if self.proc:
            self.skip_flag = True
            self.proc.kill()

    def next_job(self):
        if self.stop_flag or not self.queue:
            self.finish_queue()
            return
        row = self.queue.pop(0)
        info = self.infos[row]
        dst = os.path.join(self.output_dir(), E.output_name(info.path, self.s, self.current_lut()))
        if self.s.skip_existing and os.path.exists(dst) and os.path.getsize(dst) > 1024:
            self.set_status(row, "Exists · skipped", "skip", tip=dst)
            self.results["skip"] += 1
            self.done_count += 1
            self.update_summary()
            QTimer.singleShot(0, self.next_job)
            return
        self.cur_lut = self.lut_for_ffmpeg()
        self.cur_row, self.cur_dst, self.cur_start = row, dst, time.time()
        self.cur_measured = None
        self.skip_flag = False
        self.table.scrollToItem(self.table.item(row, COL_FILE))
        self.log(f"\n>>> {info.path}\n    → {dst}")
        if info.has_audio and self.s.audio_norm != "Off":
            self.phase = "measure"
            self.measure_err = []
            peak = self.s.audio_norm == "Normalize"
            self.set_status(row, "Peak…" if peak else "Loudness…", "run", 0)
            self.status_line.setText(f"Measuring {'peak level' if peak else 'loudness'}  "
                                     f"{os.path.basename(info.path)}  (pass 1 of 2)")
            self.log("    normalize pass 1: measuring the peak level" if peak else
                     f"    loudness pass 1: measuring for {self.s.audio_norm} LUFS")
            self.start_proc(E.loudness_measure_command(self.ffmpeg, info, self.s))
        else:
            self.start_encode()

    def start_encode(self):
        info = self.infos[self.cur_row]
        self.phase = "encode"
        cmd = E.build_command(self.ffmpeg, info, self.s, self.cur_dst, self.cur_lut, self.cur_measured)
        cmd[cmd.index("-n") if "-n" in cmd else cmd.index("-y")] = "-y"
        self.graph.reset(E.out_fps(info, self.s))
        self.set_status(self.cur_row, "Starting…", "run", 0)
        self.status_line.setText(f"Encoding  {os.path.basename(info.path)}")
        self.start_proc(cmd)

    def start_proc(self, cmd):
        self.prog = {}
        self.stderr_tail.clear()
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(self.workdir)
        self.proc.readyReadStandardOutput.connect(self.on_stdout)
        self.proc.readyReadStandardError.connect(self.on_stderr)
        self.proc.finished.connect(self.on_finished)
        self.proc.errorOccurred.connect(self.on_proc_error)
        self.proc.start(cmd[0], cmd[1:])

    def on_proc_error(self, err):
        if err == QProcess.ProcessError.FailedToStart:
            self.log("!!! FFmpeg failed to start")
            self.on_finished(-1, QProcess.ExitStatus.CrashExit)

    def on_stdout(self):
        if not self.proc:
            return
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in data.splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            self.prog[k.strip()] = v.strip()
            if k == "progress":
                self.update_progress()

    def on_stderr(self):
        if not self.proc:
            return
        data = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")
        for line in data.splitlines():
            if line.strip():
                self.stderr_tail.append(line)
                if getattr(self, "phase", "") == "measure":
                    self.measure_err.append(line)
                else:
                    self.log(line)

    def update_progress(self):
        info = self.infos[self.cur_row]
        try:
            t = int(self.prog.get("out_time_us", self.prog.get("out_time_ms", "0")) or 0) / 1e6
        except ValueError:
            t = 0
        dur = info.duration or 1
        pct = max(0.0, min(1.0, t / dur))
        if getattr(self, "phase", "") == "measure":
            self.set_status(self.cur_row, f"Loudness {pct * 100:.0f}%", "run", pct)
            self.table.viewport().update()
            self.r_progress.set(f"{pct * 100:.0f}%", caption="Loudness pass")
            return
        try:
            fps = float(self.prog.get("fps", "0") or 0)
        except ValueError:
            fps = 0
        sp = self.prog.get("speed", "").replace("x", "").strip()
        try:
            speed = float(sp)
        except ValueError:
            speed = 0
        try:
            size = int(self.prog.get("total_size", "0") or 0)
        except ValueError:
            size = 0
        if fps > 0:
            self.graph.push(fps)
        eta = (dur - t) / speed if speed > 0 else -1
        remaining_q = sum(self.infos[r].duration for r in self.queue)
        qeta = (dur - t + remaining_q) / speed if speed > 0 else -1
        self.set_status(self.cur_row, f"{pct * 100:.1f}%", "run", pct)
        self.table.viewport().update()
        self.r_progress.set(f"{pct * 100:.1f}%", caption="File progress")
        self.r_speed.set(f"{speed:.2f}×" if speed else "--",
                         caption=f"Speed  ·  {fps:.0f} fps" if fps else "Speed")
        self.r_eta.set(E.fmt_time(eta))
        self.r_qeta.set(E.fmt_time(qeta))
        self.r_size.set(E.fmt_size(size) if size else "--")
        total = self.done_count + len(self.queue) + 1
        self.setWindowTitle(f"{APP_NAME}  —  {self.done_count + 1}/{total}  ·  {pct * 100:.0f}%")

    def on_finished(self, code, status):
        if self.proc is None:
            return
        self.on_stderr()
        row, dst = self.cur_row, self.cur_dst
        proc, self.proc = self.proc, None
        proc.deleteLater()
        if getattr(self, "phase", "") == "measure" and not self.stop_flag and not self.skip_flag:
            m = E.parse_measure(self.s, "\n".join(self.measure_err)) if code == 0 else None
            self.cur_measured = m
            if m and "peak" in m:
                self.log(f"    peak {m['peak']:.1f} dBFS → pass 2: {E.NORMALIZE_PEAK - m['peak']:+.1f} dB "
                         f"to peak at {E.NORMALIZE_PEAK:.0f} dBFS")
            elif m:
                self.log(f"    measured {m['input_i']} LUFS, true peak {m['input_tp']} dBTP, LRA {m['input_lra']}"
                         f" → pass 2 (linear) to {self.s.audio_norm} LUFS")
            else:
                self.log("    level measurement unavailable (silent or unreadable audio) → "
                         + ("limiter at the -1 dBFS ceiling" if self.s.audio_norm == "Normalize"
                            else "single-pass loudnorm"))
            QTimer.singleShot(0, self.start_encode)
            return
        elapsed = time.time() - self.cur_start
        ok = code == 0 and os.path.exists(dst) and os.path.getsize(dst) > 1024 \
            and not self.stop_flag and not self.skip_flag
        if ok:
            size = os.path.getsize(dst)
            self.set_status(row, f"Done · {E.fmt_size(size)}", "done",
                            tip=f"{dst}\nEncoded in {E.fmt_time(elapsed)}")
            self.results["done"] += 1
            self.log(f"<<< done in {E.fmt_time(elapsed)}  ({E.fmt_size(size)})")
        else:
            try:
                if os.path.exists(dst):
                    os.remove(dst)
            except OSError:
                pass
            if self.stop_flag:
                self.set_status(row, "Stopped", "skip")
            elif self.skip_flag:
                self.set_status(row, "Skipped", "skip")
                self.results["skip"] += 1
            else:
                tail = "\n".join(list(self.stderr_tail)[-8:])
                self.set_status(row, "Failed", "fail", tip=tail)
                self.results["fail"] += 1
                self.log(f"!!! FAILED (exit {code})")
        self.done_count += 1
        self.update_summary()
        QTimer.singleShot(50, self.next_job)

    def finish_queue(self):
        keep_awake(False)
        self.proc = None
        self.running = False
        self.start_btn.setText("START QUEUE")
        self.start_btn.set_style("lime")
        self.skip_btn.setEnabled(False)
        for w in (self.seg_res, self.seg_frame, self.seg_scaler, self.seg_enc, self.seg_fps, self.hdr_t,
                  self.seg_interp, self.k_blur, self.lut_combo, self.preset_combo, self.recursive_t):
            w.setEnabled(True)
        self.refresh_dependent()
        self.setWindowTitle(f"{APP_NAME} — by Streaming Idiot")
        res = getattr(self, "results", {"done": 0, "fail": 0, "skip": 0})
        el = E.fmt_time(time.time() - self.queue_start)
        msg = (f"{'Stopped' if self.stop_flag else 'Finished'} in {el}  ·  {res['done']} done"
               + (f"  ·  {res['fail']} failed" if res['fail'] else "")
               + (f"  ·  {res['skip']} skipped" if res['skip'] else ""))
        self.status_line.setText(msg)
        self.status_line.setStyleSheet(f"color:{(C_RED if res['fail'] else C_GREEN).name()}")
        self.r_progress.set("--")
        self.r_speed.set("--", caption="Speed")
        self.r_eta.set("--")
        self.r_qeta.set("--")
        self.log(f"=== {msg}")
        if res["fail"]:
            self.right_seg.set_current("Log", emit=True)
        if not self.stop_flag and res["done"] and self.open_t.isChecked():
            self.open_output()
        QApplication.alert(self)

    def open_output(self):
        d = self.output_dir()
        if d and os.path.isdir(d):
            QDesktopServices.openUrl(QUrl.fromLocalFile(d))
        elif d:
            self.status_line.setText("The output folder doesn't exist yet — it's created when the queue starts.")

    def log(self, line):
        self.log_view.appendPlainText(line)

    # ---------------- updates ----------------
    def auto_check(self):
        self._bg_check = CheckWorker(self.caps.version if self.ffmpeg else "",
                                     self.qs.value("ffmpeg_channel", "Stable"))
        self._bg_check.done.connect(lambda a, f: self.on_update_results(a, f, from_dialog=False))
        self._bg_check.start()

    def _pending(self, app_r, ff_r):
        out = []
        if app_r and app_r.get("newer") and app_r.get("latest") != self.qs.value("skip_app", ""):
            out.append("app")
        ff_key = (ff_r or {}).get("published", "") + (ff_r or {}).get("asset_name", "")
        if ff_r and ff_r.get("newer") and ff_key != self.qs.value("skip_ffmpeg", ""):
            out.append("ffmpeg")
        return out

    def on_update_results(self, app_r, ff_r, from_dialog):
        a0, f0 = self.upd_results
        self.upd_results = (app_r or a0, ff_r or f0)
        if app_r is not None or ff_r is not None:
            self.qs.setValue("last_update_check", time.time())
        pend = self._pending(*self.upd_results)
        if pend:
            self.upd_btn.setText(f"Updates  ·  {len(pend)}")
            self.upd_btn.set_style("lime")
            self.upd_btn.setToolTip("New: " + " and ".join(
                {"app": f"{APP_NAME} {self.upd_results[0]['latest'] if self.upd_results[0] else ''}",
                 "ffmpeg": "FFmpeg build"}[k] for k in pend))
        else:
            self.upd_btn.setText("Updates")
            self.upd_btn.set_style("ghost")
        if not from_dialog and pend and not self.is_running():
            names = {"app": f"a new version of {APP_NAME} ({self.upd_results[0]['latest']})"
                     if self.upd_results[0] else "", "ffmpeg": "a newer FFmpeg build"}
            msg = QMessageBox(self)
            msg.setWindowTitle(APP_NAME)
            msg.setIcon(QMessageBox.Icon.Information)
            msg.setText("There's " + " and ".join(names[k] for k in pend) + ".")
            msg.setInformativeText("Would you like to see the details and download it?")
            yes = msg.addButton("Show updates", QMessageBox.ButtonRole.AcceptRole)
            msg.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
            msg.exec()
            if msg.clickedButton() is yes:
                self.open_updates(results=self.upd_results)

    def refresh_register(self):
        st = LIC.status()
        if st.licensed:
            self.reg_btn.setText("Registered")
            self.reg_btn.set_style("ghost")
        else:
            self.reg_btn.setText(f"Trial · {st.days_left} day{'s' if st.days_left != 1 else ''}  —  Register")
            self.reg_btn.set_style("lime")
        self.reg_btn.setToolTip(st.message)

    def open_register(self):
        LicenseDialog(LIC, APP_NAME, self).exec()
        self.refresh_register()

    def open_updates(self, results=None, check=False):
        if self.upd_dialog is None:
            self.upd_dialog = UpdateDialog(self)
        d = self.upd_dialog
        d.show()
        d.raise_()
        d.activateWindow()
        a, f = results or self.upd_results
        if a and f and not check:
            d.show_current()
            d.app_info, d.ff_info = a, f
            d.render_app()
            d.render_ff()
        elif not (d.worker and d.worker.isRunning()) and not (d.dl and d.dl.isRunning()):
            d.check()

    def use_ffmpeg(self, exe):
        self.ffmpeg, self.ffprobe = E.find_ffmpeg(exe)
        self.qs.setValue("ffmpeg", exe)
        self.upd_results = (self.upd_results[0], None)
        self.on_update_results(None, None, from_dialog=True)
        self.status_line.setText("New FFmpeg installed — checking NVENC and GPU scaler…")
        self.status_line.setStyleSheet(f"color:{C_TEXT.name()}")
        self.cap_worker = CapWorker(self.ffmpeg)
        self.cap_worker.done.connect(self.on_caps)
        self.cap_worker.start()
        if self.infos and any(i.error for i in self.infos):
            self.rescan()

    # ---------------- drag & drop / lifecycle ----------------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and not self.is_running():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        dirs = [p for p in paths if os.path.isdir(p)]
        files = [p for p in paths if os.path.isfile(p) and os.path.splitext(p)[1].lower() in E.VIDEO_EXTS]
        if dirs and not files:
            self.set_source(dirs[0])
        elif files:
            if not self.src_field.path:
                self.src_field.set_path(os.path.dirname(files[0]))
            self.add_paths(files)

    def closeEvent(self, e):
        if self.is_running():
            if not self._force_close and QMessageBox.question(self, APP_NAME, "An encode is running. Stop it and quit?") \
                    != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self.stop_flag = True
            self.proc.kill()
            self.proc.waitForFinished(3000)
            try:
                if os.path.exists(self.cur_dst):
                    os.remove(self.cur_dst)
            except OSError:
                pass
        keep_awake(False)
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("settings", json.dumps(self.s.to_dict()))
        if self.analysis_worker and self.analysis_worker.isRunning():
            self.analysis_worker.cancel = True
            self.analysis_worker.wait(3000)
        shutil.rmtree(self.workdir, ignore_errors=True)
        super().closeEvent(e)


def main():
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StreamingIdiot.SIUpscaleHDR")
        except Exception:
            pass
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("StreamingIdiot")
    app.setStyle("Fusion")
    app.setStyleSheet(f"QToolTip{{background:#1f1e42;color:{C_TEXT.name()};border:1px solid {C_EDGE.name()};"
                      f"padding:6px;font: 9pt '{FONT}'}}"
                      f"QMessageBox{{background:#24234d}} QMessageBox QLabel{{color:{C_TEXT.name()}}}"
                      f"LicenseDialog, RequestDialog{{background:#24234d}}"
                      f"LicenseDialog QLabel, RequestDialog QLabel{{color:{C_TEXT.name()}}}"
                      f"LicenseDialog QLineEdit, LicenseDialog QPlainTextEdit, RequestDialog QLineEdit,"
                      f"RequestDialog QPlainTextEdit{{background:#16152f;color:{C_TEXT.name()};"
                      f"border:1px solid {C_EDGE.name()};border-radius:4px;padding:4px}}"
                      f"LicenseDialog QPushButton, RequestDialog QPushButton{{background:#34336a;color:#dcdcf5;"
                      f"border:1px solid {C_EDGE.name()};border-radius:6px;padding:6px 14px;font: 600 9pt '{FONT}'}}"
                      f"LicenseDialog QPushButton:hover, RequestDialog QPushButton:hover{{background:#403f7c}}"
                      f"LicenseDialog QPushButton:default, RequestDialog QPushButton:default{{background:#86d33a;"
                      f"color:#132209;border-color:#c9f25e}}")
    splash = Splash()
    splash.show()
    splash.step("settings", 4)
    splash.pump(120)
    # 30-day trial, then a registration code is required
    splash.step("license", 14)
    if not LIC.status().licensed:
        splash.hide()          # the registration dialog shows instead
    st = enforce(LIC, APP_NAME)
    if st is None:
        sys.exit(0)
    splash.show()
    splash.step("license", 24, state="ok",
                note=(st.tier_name or "registered") if st.licensed else
                (f"trial, {st.days_left} days left" if st.state == "trial" else "limited"))
    w = Main(splash)
    # wait (up to 12 s) for the NVENC / GPU check so the window opens fully ready
    if w.cap_worker is not None and w.cap_worker.isRunning():
        loop = QEventLoop()
        w.cap_worker.finished.connect(loop.quit)
        QTimer.singleShot(12000, loop.quit)
        if w.cap_worker.isRunning():
            loop.exec()
        app.processEvents()   # deliver on_caps
        if w.cap_worker.isFinished():
            c = w.caps
            splash.step("caps", 96, state="ok" if (c.nvenc_hevc or c.vt_hevc or c.x265) else "warn",
                        note=c.gpu_name or ("NVENC ready" if c.nvenc_hevc else
                                            "Apple HEVC ready" if c.vt_hevc else "CPU only"))
        else:
            splash.step("caps", 96, state="warn", note="still running")
    splash.finish()
    w.show()
    w.raise_()
    w.activateWindow()
    # command-line: folder or files
    args = [a for a in sys.argv[1:] if os.path.exists(a)]
    if args:
        if os.path.isdir(args[0]):
            w.set_source(args[0])
        else:
            w.add_paths([a for a in args if os.path.isfile(a)])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
