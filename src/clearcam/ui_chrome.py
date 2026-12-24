"""Angular WaveCAM chrome. These widgets don't paint the PCB canvas."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QPushButton, QStyle, QStyleOptionButton, QWidget

from .ui_theme import (
    ICE, ICON_ACTIVE, ICON_DISABLED, ICON_NORMAL, ICON_PRIMARY, PINK, VIOLET,
    PORCELAIN, PORCELAIN_ICON_DISABLED, PORCELAIN_INK, PORCELAIN_PRIMARY_INK,
    PORCELAIN_STATE_INK, appearance_for,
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
        """Round, layered porcelain with a cobalt/violet signal treatment."""
        state = QStyle.StateFlag
        enabled = bool(opt.state & state.State_Enabled)
        pressed = enabled and bool(opt.state & state.State_Sunken)
        checked = enabled and bool(opt.state & state.State_On)
        focused = enabled and bool(opt.state & state.State_HasFocus)
        hovered = enabled and bool(opt.state & state.State_MouseOver)
        primary = bool(self.property("primary"))
        accent = bool(self.property("accent"))
        if not enabled:
            bg, shade, edge, ink = "#F3F5FA", "#EDF1F8", "#DCE3EF", PORCELAIN_ICON_DISABLED
        elif checked:
            bg, shade, edge, ink = "#EAF1FF", "#DDE7FF", "#7291E5", PORCELAIN_STATE_INK
            if hovered:
                shade, edge = "#D5E1FF", "#5F7BCD"
        elif primary:
            bg, shade, edge, ink = "#195BD5", "#4F3FCF", "#3052C7", PORCELAIN_PRIMARY_INK
            if hovered:
                bg, shade = "#1450C2", "#4A36BF"
        elif accent:
            bg, shade, edge, ink = "#F3F4FF", "#EBECFD", "#C4CBF1", "#354B99"
            if hovered:
                shade, edge = "#E3E7FF", "#9AABE8"
        else:
            bg, shade, edge, ink = "#FFFFFF", "#F7F9FE", "#CFDAEF", PORCELAIN_INK
            if hovered:
                shade, edge = "#EAF1FF", "#95ABE3"
        if pressed:
            bg, shade = shade, bg
        if focused:
            edge = "#555ED4"

        rect = QRectF(opt.rect).adjusted(.8, .7, -.8, -1.65)
        radius = 10 if rect.height() >= 30 else 7
        face = QPainterPath()
        face.addRoundedRect(rect, radius, radius)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if not pressed and enabled:
                painter.fillPath(face.translated(0, 1), QColor("#D9E1F1"))
            grad = _gradient(rect, bg, shade)
            if enabled and primary and not checked:
                grad.setStart(rect.topLeft())
                grad.setFinalStop(rect.bottomRight())
            painter.fillPath(face, grad)
            painter.setPen(QPen(QColor(edge), 1.55 if focused else 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(face)
            if focused:
                # Not just a hue change for keyboard users.
                inset = rect.adjusted(2.3, 2.2, -2.3, -2.2)
                painter.setPen(QPen(QColor("#CAD7FF" if primary else "#8A96DC"), 1))
                painter.drawRoundedRect(inset, radius - 2, radius - 2)
            if checked:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#4867D6"))
                painter.drawEllipse(QPointF(rect.right() - 6.5, rect.top() + 6), 1.55, 1.55)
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
        width, height = self.width(), self.height()
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect())
            mist = QLinearGradient(rect.topLeft(), rect.bottomRight())
            mist.setColorAt(0, QColor("#FBFDFF"))
            mist.setColorAt(.65, QColor("#F5F8FF"))
            mist.setColorAt(1, QColor("#EEF0FF"))
            painter.fillRect(rect, mist)
            painter.fillRect(QRectF(0, height - 1, width, 1), QColor("#C8D7F1"))
            # A quiet double signal below the wordmark, leaving button hit
            # targets and status rows unchanged.
            edge = height - 3.7
            led = QLinearGradient(12, edge, 209, edge)
            for stop, color in ((0, "#17A5CD"), (.52, "#5483E7"), (1, "#A377E8")):
                led.setColorAt(stop, QColor(color))
            top_line = QPainterPath(QPointF(15, edge))
            top_line.cubicTo(67, edge, 70, edge - 3, 94, edge - 3)
            top_line.cubicTo(129, edge - 3, 142, edge, 203, edge)
            painter.setPen(QPen(QBrush(led), 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(top_line)
            if width >= 1200:
                # Tapered layers taken from the icon's silhouette, not lifted
                # image pixels. At compact widths they are deliberately absent.
                painter.save()
                painter.translate(width - min(286, width - 1085), 0)
                span = min(286, width - 1085)
                painter.scale(span / 280, height / 74)
                front = QPainterPath(QPointF(2, 55))
                front.cubicTo(56, 56, 80, 49, 114, 27)
                front.cubicTo(150, 3, 172, 7, 208, 15)
                front.cubicTo(237, 21, 256, 15, 288, -5)
                front.lineTo(288, 21)
                front.cubicTo(255, 37, 236, 40, 201, 33)
                front.cubicTo(162, 25, 148, 31, 119, 46)
                front.cubicTo(79, 67, 38, 68, 2, 60)
                front.closeSubpath()
                ribbon = QLinearGradient(3, 56, 285, 12)
                for t, color in ((0, "#EEF8FD"), (.42, "#C1E2F8"), (.76, "#BBC9F6"), (1, "#BAC5F4")):
                    ribbon.setColorAt(t, QColor(color))
                painter.fillPath(front, ribbon)

                echo = QPainterPath(QPointF(55, 69))
                echo.cubicTo(112, 65, 133, 42, 170, 43)
                echo.cubicTo(211, 43, 221, 57, 261, 43)
                echo.cubicTo(273, 39, 282, 33, 288, 29)
                echo.lineTo(288, 47)
                echo.cubicTo(256, 69, 227, 64, 192, 57)
                echo.cubicTo(155, 50, 138, 61, 105, 70)
                echo.cubicTo(86, 75, 68, 74, 55, 73)
                echo.closeSubpath()
                phase = QLinearGradient(59, 67, 283, 38)
                for t, color in ((0, "#F0F5FF"), (.51, "#D9D7FA"), (1, "#C9B7F2")):
                    phase.setColorAt(t, QColor(color))
                painter.fillPath(echo, phase)
                painter.setBrush(QColor("#F9FBFF"))
                painter.setPen(QPen(QColor("#93A9E8"), 1.4))
                painter.drawEllipse(QPointF(234, 29), 4.7, 4.7)
                painter.restore()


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
