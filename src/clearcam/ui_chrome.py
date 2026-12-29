"""Angular WaveCAM chrome. These widgets don't paint the PCB canvas."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QPushButton, QStyle, QStyleOptionButton, QWidget

from .ui_theme import (
    ICE, ICON_ACTIVE, ICON_DISABLED, ICON_NORMAL, ICON_PRIMARY, PINK, VIOLET,
    PORCELAIN, PORCELAIN_ICON_DISABLED, PORCELAIN_INK, PORCELAIN_PRIMARY_INK,
    PORCELAIN_STATE_INK, LIGHT, appearance_for,
)


def _path(*points: tuple[float, float]) -> QPainterPath:
    shape = QPainterPath(QPointF(*points[0]))
    for point in points[1:]:
        shape.lineTo(*point)
    return shape


def _gradient(rect: QRectF, top: str, bottom: str) -> QLinearGradient:
    color = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    color.setColorAt(0, QColor(top))
    color.setColorAt(1, QColor(bottom))
    return color


def _line(painter, color, width, points):
    painter.setPen(QPen(QColor(color), width))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(_path(*points))


class CyberButton(QPushButton):
    """A native push button with laser-cut corners and state-dependent trim.

    Standard Qt button accessibility, keyboard/mouse events, size hints, menus
    and auto-default behavior are untouched. Only paint is customized.
    """

    def paintEvent(self, event):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        if appearance_for(self) == PORCELAIN:
            self._paint_porcelain(opt)
            return
        state = QStyle.StateFlag
        enabled = bool(opt.state & state.State_Enabled)
        pressed = enabled and bool(opt.state & state.State_Sunken)
        checked = enabled and bool(opt.state & state.State_On)
        focused = enabled and bool(opt.state & state.State_HasFocus)
        hovered = enabled and bool(opt.state & state.State_MouseOver)
        primary = bool(self.property("primary"))
        accent = bool(self.property("accent"))
        magenta = self.property("signal") == "magenta"
        trim = None
        if not enabled:
            bg, shade, edge, ink = "#171F33", "#10182A", "#303A52", ICON_DISABLED
        elif checked:
            bg, shade, edge, ink = "#173E51", "#0B263B", "#389AB4", ICON_ACTIVE
            if hovered:
                bg, edge = "#1B5266", ICE
            trim = ICE
        elif primary:
            bg, shade, edge, ink = "#7AF9FF", "#2DBADA", "#83F9FF", ICON_PRIMARY
            if hovered:
                bg, shade = "#C4FFFF", "#58DDF5"
            trim = "#D9FFFF"
        elif magenta:
            bg, shade, edge, ink = "#302047", "#20152F", "#955792", VIOLET
            if hovered:
                bg, edge = "#472656", PINK
            trim = PINK
        elif accent:
            bg, shade, edge, ink = "#172E48", "#101E37", "#4C7C9F", "#C5F6FF"
            if hovered:
                bg, edge = "#21445B", ICE
            trim = "#62DAF0"
        else:
            bg, shade, edge, ink = "#19243D", "#111B31", "#455678", ICON_NORMAL
            if hovered:
                bg, edge, ink = "#263A58", "#78CDD9", ICON_ACTIVE
        if pressed:
            bg, shade = shade, bg
        if focused:
            edge = "#E5FFFF" if not primary else "#FBF2FF"

        rect = QRectF(opt.rect).adjusted(.65, .65, -.65, -.65)
        left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
        clip = 5.5 if rect.height() >= 30 else 3.8
        shape = _path((left, top), (right - clip, top), (right, top + clip),
                      (right, bottom), (left + clip, bottom), (left, bottom - clip), (left, top))
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillPath(shape, _gradient(rect, bg, shade))
            painter.setPen(QPen(QColor(edge), 1.2 if focused else 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(shape)
            if trim:
                if checked:
                    _line(painter, trim, 3, [(left + clip + 1, bottom - 1.4),
                                             (right - 1.0, bottom - 1.4)])
                else:
                    span = 12.0 if (primary or magenta) else 8.0
                    _line(painter, trim, 1.6, [(right - clip - span, top),
                                               (right - clip, top), (right, top + clip)])
            if focused:
                # A second inset corner makes focus recognizable even grayscale.
                focus_ink = "#185065" if primary else "#DEFFFF"
                _line(painter, focus_ink, 1,
                      [(left + 3, top + 11), (left + 3, top + 3), (left + 11, top + 3)])
                _line(painter, focus_ink, 1,
                      [(right - 11, bottom - 3), (right - 3, bottom - 3), (right - 3, bottom - 11)])
            self._paint_caption(painter, opt, ink, enabled, pressed, checked, hovered)

    def _paint_porcelain(self, opt):
        """Flat, task-first workbench chrome; native button events remain intact."""
        state = QStyle.StateFlag
        enabled = bool(opt.state & state.State_Enabled)
        pressed = enabled and bool(opt.state & state.State_Sunken)
        checked = enabled and bool(opt.state & state.State_On)
        focused = enabled and bool(opt.state & state.State_HasFocus)
        hovered = enabled and bool(opt.state & state.State_MouseOver)
        primary = bool(self.property("primary"))
        accent = bool(self.property("accent"))
        if not enabled:
            bg, edge, ink = LIGHT["disabled_bg"], LIGHT["border"], LIGHT["disabled"]
        elif checked:
            bg, edge, ink = LIGHT["selected"], LIGHT["primary"], LIGHT["focus"]
        elif primary:
            bg = LIGHT["primary_pressed"] if pressed else LIGHT["primary_hover"] if hovered else LIGHT["primary"]
            edge, ink = bg, "#FFFFFF"
        elif accent:
            bg, edge, ink = (LIGHT["selected"] if pressed or hovered else LIGHT["accent"],
                             LIGHT["accent_border"], LIGHT["focus"])
        else:
            bg = LIGHT["selected"] if pressed else LIGHT["hover"] if hovered else LIGHT["surface"]
            edge, ink = LIGHT["border"], LIGHT["ink"]
        if focused:
            edge = LIGHT["focus"] if not primary else "#FFFFFF"
        rect = QRectF(opt.rect).adjusted(.8, .8, -.8, -.8)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor(bg))
            painter.setPen(QPen(QColor(edge), 1.5 if focused else 1))
            painter.drawRoundedRect(rect, 4, 4)
            if focused:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#FFFFFF" if primary else LIGHT["focus"]), 1))
                painter.drawRoundedRect(rect.adjusted(2,2,-2,-2), 2, 2)
            if checked:
                painter.fillRect(QRectF(rect.left()+5, rect.bottom()-3, rect.width()-10, 2), QColor(LIGHT["primary"]))
            self._paint_caption(painter, opt, ink, enabled, pressed, checked, hovered)

    def _paint_caption(self, painter, opt, ink, enabled, pressed, checked, hovered):
        text_flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextShowMnemonic)
        if not self.style().styleHint(QStyle.StyleHint.SH_UnderlineShortcut, opt, self):
            text_flags |= int(Qt.TextFlag.TextHideMnemonic)
        text_width = painter.fontMetrics().size(text_flags, opt.text).width()
        icon_width = 0 if opt.icon.isNull() else opt.iconSize.width()
        gap = 4 if icon_width and opt.text else 0
        area_width = text_width + gap + icon_width
        content = QRect((self.width() - area_width) // 2, int(pressed), area_width, self.height())
        if icon_width:
            logical = QRect(content.x(), (content.height() - opt.iconSize.height()) // 2 + content.y(),
                            icon_width, opt.iconSize.height())
            target = QStyle.visualRect(opt.direction, content, logical)
            mode = (QIcon.Mode.Disabled if not enabled else
                    QIcon.Mode.Active if hovered else QIcon.Mode.Normal)
            opt.icon.paint(painter, target, Qt.AlignmentFlag.AlignCenter, mode,
                           QIcon.State.On if checked else QIcon.State.Off)
        label = QRect(content.x() + icon_width + gap, content.y(), text_width, content.height())
        painter.setPen(QColor(ink))
        painter.drawText(QStyle.visualRect(opt.direction, content, label), text_flags, opt.text)


class ChromeHeader(QFrame):
    """Rainy-city light-bar translated into PCB bus traces, not a wallpaper."""

    def paintEvent(self, event):
        super().paintEvent(event)
        width, height = self.width(), self.height()
        if width < 32 or height < 12:
            return
        if appearance_for(self) == PORCELAIN:
            self._paint_porcelain()
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect())
            painter.fillRect(rect, _gradient(rect, "#1B2140", "#0D1429"))
            horizon = QLinearGradient(0, 0, width, 0)
            for x, color in ((0, "#173954"), (.37, "#191F3B"), (.68, "#161A33"), (1, "#362043")):
                horizon.setColorAt(x, QColor(color))
            painter.setOpacity(.55)
            painter.fillRect(rect, horizon)
            painter.setOpacity(1)

            painter.fillRect(QRectF(0, 0, width, 1), QColor("#344267"))
            painter.fillRect(QRectF(0, height - 1, width, 1), QColor("#30475E"))
            painter.fillRect(QRectF(14, 0, min(138, width * .22), 2), QColor(PINK))
            painter.fillRect(QRectF(157, 0, 23, 1), QColor("#814876"))
            edge = height - 3
            lead = min(160, width * .25)
            tail = min(276, width * .3)
            cyan_bus = [(0, edge), (lead, edge), (lead + 6, edge - 5), (tail, edge - 5)]
            _line(painter, "#193F5D", 5, cyan_bus)
            _line(painter, ICE, 1.5, cyan_bus)
            painter.setBrush(QColor(ICE))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(tail, edge - 5), 1.7, 1.7)

            atrium = [(width - 176, edge), (width - 70, edge), (width - 64, edge - 7), (width - 15, edge - 7)]
            _line(painter, "#3B2455", 5, atrium)
            _line(painter, PINK, 1.3, atrium)
            for index in range(7):
                x = width - 226 - index * 7
                _line(painter, "#53627B" if index == 0 else "#343D57", 1, [(x, height - 4), (x, height - 7)])
            if width >= 1220:
                # No traces cross the tool groups. They sit under the static local label.
                fx = width - 216
                for i, color in enumerate(("#3A768B", "#563665", "#335970")):
                    x, y = fx + i * 13, 15 + 6 * i
                    _line(painter, color, 1, [(x, y), (x + 30, y), (x + 40, y + 10), (width - 11, y + 10)])


    def _paint_porcelain(self):
        # No decorative ribbons behind action labels. One subtle brand rule.
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(LIGHT["surface"]))
            painter.fillRect(QRectF(0, self.height()-1, self.width(), 1), QColor(LIGHT["border"]))
            painter.fillRect(QRectF(0, self.height()-2, 112, 2), QColor(LIGHT["primary"]))


class TraceRule(QWidget):
    """Subtle copper-pad section divider; zero interactive state."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(4)

    def paintEvent(self, event):
        width = self.width()
        with QPainter(self) as painter:
            if appearance_for(self) == PORCELAIN:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.fillRect(QRectF(0, 2, width, 1), QColor("#CBD7EE"))
                signal = QLinearGradient(0, 1, width, 1)
                for x, color in ((0, "#338ACC"), (.53, "#6888DD"), (1, "#8E68DF")):
                    signal.setColorAt(x, QColor(color))
                painter.setPen(QPen(QBrush(signal), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                trace = QPainterPath(QPointF(2, 2.5))
                trace.cubicTo(width * .18, 2.5, width * .21, .8, width * .34, .8)
                trace.cubicTo(width * .52, .8, width * .55, 2.5, width - 3, 2.5)
                painter.drawPath(trace)
                return
            painter.fillRect(QRectF(0, 2, width, 1), QColor("#34435F"))
            painter.fillRect(QRectF(0, 1, min(48, width / 2), 2), QColor("#589CC8"))
            painter.fillRect(QRectF(0, 0, 3, 4), QColor(ICE))
            painter.fillRect(QRectF(max(0, width - 13), 1, min(13, width), 2), QColor(PINK))
