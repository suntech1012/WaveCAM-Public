"""WaveCAM workbench glyphs. All artwork is drawn locally with Qt.

There are no icon font or SVG plugin requirements. Coordinates are on a
20-unit grid, with a minimum 2-unit inset. Keep the text gap outside the
drawing grid so geometries are identical on compact and high-DPI displays.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from PySide6.QtWidgets import QAbstractButton

from .ui_theme import (
    CYBER, ICE, ICON_ACTIVE, ICON_DISABLED, ICON_NORMAL, ICON_PRIMARY, PAD,
    PINK, PORCELAIN, PORCELAIN_ICON, PORCELAIN_ICON_DISABLED,
    PORCELAIN_PRIMARY_INK, PORCELAIN_STATE_INK, PORCELAIN_TINT, VIOLET, appearance_for,
)


HEADER_GLYPHS = {
    "folder_btn": "open", "fit_btn": "fit", "mirror_btn": "mirror",
    "rotate_btn": "rotate", "measure_btn": "measure",
    "analysis_btn": "analysis", "sim_btn": "sim",
}


def _pen(color: str, width: float, soft: bool = False) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap if soft else Qt.PenCapStyle.FlatCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin if soft else Qt.PenJoinStyle.BevelJoin)
    return pen


def _line(*points: tuple[float, float]) -> QPainterPath:
    path = QPainterPath(QPointF(*points[0]))
    for pt in points[1:]:
        path.lineTo(*pt)
    return path


def board_mark_pixmap(size: int, dpr: float = 2) -> QPixmap:
    """Signal ribbon: layered PCB routes on a porcelain tile; no letterform."""
    pix = QPixmap(round(size * dpr), round(size * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.GlobalColor.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 40, size / 40)
        tile = QPainterPath()
        tile.addRoundedRect(QRectF(1.4, 1.4, 37.2, 37.2), 10.0, 10.0)
        porcelain = QLinearGradient(3, 3, 37, 38)
        porcelain.setColorAt(0, QColor("#FFFFFF"))
        porcelain.setColorAt(1, QColor("#E4EBFF"))
        p.fillPath(tile, porcelain)
        # Wide beveled signal rising to a round copper via.
        signal = QPainterPath(QPointF(7.3, 24.7))
        signal.cubicTo(11.5, 26.1, 16.1, 22.7, 18.4, 17.7)
        signal.cubicTo(21.4, 11.4, 25.2, 7.5, 29.8, 8.8)
        signal.cubicTo(34.4, 10.0, 34.4, 16.3, 30.5, 18.4)
        signal.cubicTo(26.5, 20.6, 23.6, 18.3, 20.7, 21.7)
        signal.cubicTo(16.9, 26.7, 12.9, 30.3, 8.1, 29.4)
        signal.cubicTo(5.5, 28.9, 5.5, 25.1, 7.3, 24.7)
        signal.closeSubpath()
        wave = QLinearGradient(7, 28, 33, 10)
        for stop, ink in ((0, "#04AFC9"), (.43, "#0079F5"), (1, "#2446DD")):
            wave.setColorAt(stop, QColor(ink))
        p.fillPath(signal, wave)
        # The lower route peels away as a second copper layer.
        echo = QPainterPath(QPointF(16.1, 31.0))
        echo.cubicTo(20.8, 30.0, 22.6, 24.5, 26.0, 23.6)
        echo.cubicTo(28.2, 23.0, 30.5, 23.9, 32.1, 22.1)
        echo.cubicTo(33.2, 26.2, 29.3, 28.7, 26.7, 28.7)
        echo.cubicTo(22.3, 28.6, 20.0, 34.6, 16.1, 33.4)
        echo.cubicTo(14.9, 33.0, 15.0, 31.3, 16.1, 31.0)
        echo.closeSubpath()
        phase = QLinearGradient(15, 32, 33, 23)
        phase.setColorAt(0, QColor("#2471F5"))
        phase.setColorAt(.65, QColor("#5755ED"))
        phase.setColorAt(1, QColor("#8C48DE"))
        p.fillPath(echo, phase)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F1F4FF"))
        radius = 1.95 if size >= 24 else 2.35
        p.drawEllipse(QPointF(28.9, 13.7), radius, radius)
    return pix


def make_app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
        icon.addPixmap(board_mark_pixmap(size, 1))
    return icon


def _draw(p: QPainter, name: str, ink: str, accent: str, soft: bool = False) -> None:
    def stroke(path, color=ink, width=1.8):
        p.setPen(_pen(color, width, soft))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def box(x, y, w, h, color=ink, filled=False):
        k = min(1.8, h * .24)
        path = _line((x, y), (x + w - k, y), (x + w, y + k), (x + w, y + h),
                     (x + k, y + h), (x, y + h - k), (x, y))
        if filled:
            p.fillPath(path, QColor(color))
        stroke(path, color, 1.6)

    def dot(x, y, r, color=accent):
        path = QPainterPath()
        path.addEllipse(QPointF(x, y), r, r)
        p.fillPath(path, QColor(color))

    if name == "open":
        stroke(_line((2, 15.5), (2, 4.8), (3.2, 3.6), (8, 3.6), (10, 5.6),
                     (15.5, 5.6), (16.5, 6.6), (16.5, 8.3)))
        flap = _line((2, 16), (4.1, 8.5), (18.1, 8.5), (16, 16), (2, 16))
        stroke(flap, accent)
    elif name == "fit":
        for x, y, dx, dy in ((2.5, 3, 1, 1), (17.5, 3, -1, 1),
                             (2.5, 17, 1, -1), (17.5, 17, -1, -1)):
            stroke(_line((x, y + 4 * dy), (x, y), (x + 4 * dx, y)))
        box(7, 7.5, 6, 5, accent)
    elif name == "mirror":
        for y in (2.2, 8.6, 15):
            stroke(_line((10, y), (10, y + 2.8)), accent, 1.5)
        stroke(_line((2, 14.8), (6.8, 5), (6.8, 14.8), (2, 14.8)), ink, 1.6)
        shape = _line((18, 14.8), (13.2, 5), (13.2, 14.8), (18, 14.8))
        p.fillPath(shape, QColor(accent))
        stroke(shape, accent, 1.6)
    elif name == "rotate":
        path = QPainterPath()
        ring = QRectF(3, 3, 14, 14)
        path.arcMoveTo(ring, -35)
        path.arcTo(ring, -35, -298)
        stroke(path)
        stroke(_line((12.3, 7.5), (17.2, 7.5), (17.2, 2.6)), accent, 2)
        stroke(_line((10, 8.2), (11.8, 10), (10, 11.8), (8.2, 10), (10, 8.2)), accent, 1.4)
    elif name == "measure":
        p.save()
        p.translate(10, 10)
        p.rotate(-45)
        box(-8.5, -3.7, 17, 7.4)
        for x, length in ((-4.6, 2.8), (0, 4.2), (4.6, 2.8)):
            stroke(_line((x, -3.4), (x, -3.4 + length)), accent, 1.6)
        p.restore()
    elif name == "help":
        ring = QPainterPath()
        ring.addEllipse(QPointF(10, 10), 8, 8)
        stroke(ring)
        hook = QPainterPath(QPointF(7.4, 8))
        hook.cubicTo(7.4, 4.5, 12.6, 4.5, 12.6, 8)
        hook.cubicTo(12.6, 10, 10, 10, 10, 11.8)
        stroke(hook)
        dot(10, 14.4, 1)
    elif name == "find":
        path = QPainterPath()
        path.addEllipse(QPointF(8.3, 8.3), 5.9, 5.9)
        stroke(path)
        stroke(_line((12.6, 12.6), (17.5, 17.5)), accent, 2.4)
        stroke(_line((6, 8.3), (10.6, 8.3)), accent, 1.45)
        stroke(_line((8.3, 6), (8.3, 10.6)), accent, 1.45)
    elif name == "panel":
        for x, y in ((2.5, 2.5), (11.7, 2.5), (2.5, 11.7)):
            box(x, y, 5.8, 5.8)
        box(11.7, 11.7, 5.8, 5.8, accent, True)
    elif name == "dfm":
        # Checklist with a contrasting check mark, legible at toolbar size.
        stroke(_line((7, 3.7), (4, 3.7), (4, 17.5), (16, 17.5),
                     (16, 3.7), (13, 3.7)), ink, 1.6)
        box(7, 2.3, 6, 3.2, ink)
        stroke(_line((6.8, 9.8), (9, 12), (13.4, 7.9)), accent, 1.9)
        stroke(_line((7, 14.7), (13.2, 14.7)), ink, 1.35)
    elif name == "compare":
        stroke(_line((10.5, 5), (10.5, 2.4), (2.4, 2.4), (2.4, 13), (5, 13)), ink, 1.6)
        stroke(_line((5, 6.2), (7.7, 6.2)), ink, 1.55)
        box(7.5, 8, 10, 9.5, accent)
        stroke(_line((10.6, 12.75), (14.4, 12.75)), accent, 1.55)
        stroke(_line((12.5, 10.85), (12.5, 14.65)), accent, 1.55)
    elif name == "sim":
        stroke(_line((2, 7), (10, 2.5), (18, 7), (10, 11.5), (2, 7)))
        dot(10, 7, 1.55)
        for y in (10.7, 14.3):
            stroke(_line((2.3, y), (10, y + 4), (17.7, y)), accent, 1.6)
    elif name == "side":
        stroke(_line((8, 4), (3, 4), (3, 16), (8, 16)))
        stroke(_line((8, 4), (14, 2), (14, 8), (8, 10), (8, 4)), accent, 1.6)
        turn = QPainterPath(QPointF(17.5, 11.1))
        turn.quadTo(17.5, 15, 11.3, 15)
        stroke(turn)
        stroke(_line((13.5, 12.5), (10.8, 15), (13.5, 17.5)))
    elif name == "preview":
        stroke(_line((8.5, 4), (3, 4), (3, 17), (16, 17), (16, 11.5)))
        stroke(_line((9, 11), (17, 3)), accent)
        stroke(_line((11.8, 3), (17, 3), (17, 8.2)), accent)
    elif name == "export":
        stroke(_line((3, 12), (3, 16.8), (17, 16.8), (17, 12)))
        stroke(_line((10, 2.2), (10, 12)), accent)
        stroke(_line((5.9, 8), (10, 12.1), (14.1, 8)), accent)
    elif name == "analysis":
        shape = _line((3, 11), (3, 16), (17, 16), (17, 4), (11, 4))
        stroke(shape)
        stroke(_line((5, 12), (8, 9), (11, 11), (15, 6)), accent, 1.75)
        dot(5, 12, 1.32)
        dot(15, 6, 1.45)
    elif name == "keys":
        box(2, 4.5, 16, 11)
        for x, y in ((5, 7.7), (8.4, 7.7), (11.7, 7.7), (15, 7.7)):
            dot(x, y, .9)
        stroke(_line((5.7, 12.3), (14.3, 12.3)), accent, 1.6)
    elif name == "appearance":
        ribbon = QPainterPath(QPointF(2, 13.3))
        ribbon.cubicTo(6, 13.5, 8.5, 8.5, 12, 6.5)
        ribbon.cubicTo(14, 5.4, 16, 5.6, 17, 6.8)
        stroke(ribbon, ink, 2)
        echo = QPainterPath(QPointF(5, 16.5))
        echo.cubicTo(9.5, 16.5, 10.6, 11.9, 14, 11.3)
        echo.cubicTo(15.5, 11.1, 17, 11.2, 18, 9.8)
        stroke(echo, accent, 1.9)
        dot(17.0, 6.8, 1.4)
    elif name == "background":
        ring = QPainterPath()
        ring.addEllipse(QPointF(10, 10), 7.3, 7.3)
        stroke(ring)
        half = QPainterPath(QPointF(10, 2.7))
        half.arcTo(QRectF(2.7, 2.7, 14.6, 14.6), 90, 180)
        p.fillPath(half, QColor(accent))
    elif name == "eye":
        eye = QPainterPath(QPointF(1.6, 10))
        eye.cubicTo(5.7, 2.6, 14.3, 2.6, 18.4, 10)
        eye.cubicTo(14.3, 17.4, 5.7, 17.4, 1.6, 10)
        stroke(eye, ink, 1.55)
        dot(10, 10, 2.5)
    elif name == "eye_off":
        eye = QPainterPath(QPointF(1.6, 10))
        eye.quadTo(3.1, 7.4, 5.6, 6)
        eye.moveTo(9.5, 4.5)
        eye.quadTo(15.3, 4.1, 18.4, 10)
        eye.quadTo(17.5, 12, 15.3, 13.8)
        eye.moveTo(11.2, 15.4)
        eye.quadTo(5, 16.2, 1.6, 10)
        stroke(eye, ink, 1.55)
        stroke(_line((3, 3), (17, 17)), ink, 1.9)
    else:
        raise ValueError(f"Unknown workbench glyph: {name}")


def _raster(name, ink, accent, size, gap, dpr, soft=False):
    pix = QPixmap((size + gap) * dpr, size * dpr)
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.GlobalColor.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 20, size / 20)
        _draw(p, name, ink, accent, soft)
    return pix


def make_button_icon(name: str, color: str = ICON_NORMAL, size: int = 16,
                     detail_color: str = ICE, appearance: str = CYBER) -> QIcon:
    """Keep distinct 1x/2x/3x pixmaps: never flatten a HiDPI icon to 16px."""
    icon = QIcon()
    soft = appearance == PORCELAIN
    primary = color.lower() == (PORCELAIN_PRIMARY_INK if soft else ICON_PRIMARY).lower()
    modes = QIcon.Mode
    for state in (QIcon.State.Off, QIcon.State.On):
        on = state == QIcon.State.On
        if soft:
            ink = PORCELAIN_STATE_INK if on else color
            tint = "#3966C9" if on else detail_color
            if primary:
                tint = "#DBEAFF"
            disabled = PORCELAIN_ICON_DISABLED
            active = PORCELAIN_STATE_INK if on else color
        else:
            ink = ICON_ACTIVE if on else color
            tint = color if primary else (ICE if on else detail_color)
            disabled = ICON_DISABLED
            active = color if primary else ICON_ACTIVE
        for mode, fg, detail in (
            (modes.Normal, ink, tint),
            (modes.Active, active, tint),
            (modes.Disabled, disabled, disabled),
        ):
            for dpr in (1, 2, 3):
                icon.addPixmap(_raster(name, fg, detail, size, 3, dpr, soft), mode, state)
    return icon


def make_eye_icon(open_eye: bool, appearance: str = CYBER, swatch: str | None = None) -> QIcon:
    """The light palette keeps labels dark and shows the exact CAM hue here."""
    icon = QIcon()
    name = "eye" if open_eye else "eye_off"
    soft = appearance == PORCELAIN
    if soft:
        ink, detail = ("#365589", "#3561BD") if open_eye else ("#697B98", "#697B98")
    else:
        ink, detail = ("#ABD7F2", ICE) if open_eye else ("#8296B3", "#8296B3")
    for dpr in (1, 2, 3):
        if swatch is None:
            pix = _raster(name, ink, detail, 18, 0, dpr, soft)
        else:
            pix = QPixmap(25 * dpr, 18 * dpr)
            pix.setDevicePixelRatio(dpr)
            pix.fill(Qt.GlobalColor.transparent)
            with QPainter(pix) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.save()
                painter.translate(.1, 1.25)
                painter.scale(.775, .775)
                _draw(painter, name, ink, detail, soft)
                painter.restore()
                painter.setBrush(QColor(swatch))
                painter.setPen(QPen(QColor("#8799B6"), .8))
                painter.drawRoundedRect(QRectF(18.0, 4.1, 5.8, 9.8), 1.65, 1.65)
        for mode in (QIcon.Mode.Normal, QIcon.Mode.Selected):
            icon.addPixmap(pix, mode)
    return icon


def make_layer_row_icon(visible: bool, appearance: str, swatch: str) -> QIcon:
    """A large sidebar-only color chip, plus an independent eye affordance."""
    icon = QIcon()
    soft = appearance == PORCELAIN
    if soft:
        ink, eye_detail = ("#365A9B", "#3562BC") if visible else ("#77808E", "#77808E")
        chip = swatch if visible else "#AEB5BF"
        edge = "#8192AD" if visible else "#929AA7"
    else:
        ink, eye_detail = ("#ABD7F2", ICE) if visible else ("#9BA4B4", "#9BA4B4")
        chip = swatch if visible else "#565D6B"
        edge = "#657795" if visible else "#6B7484"
    name = "eye" if visible else "eye_off"
    for dpr in (1, 2, 3):
        pix = QPixmap(40 * dpr, 20 * dpr)
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        with QPainter(pix) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.save()
            painter.translate(0.3, 2.3)
            painter.scale(.78, .78)
            _draw(painter, name, ink, eye_detail, soft)
            painter.restore()
            painter.setPen(QPen(QColor(edge), 1))
            painter.setBrush(QColor(chip))
            painter.drawRoundedRect(QRectF(18.5, 3, 17, 14), 3, 3)
        for mode in (QIcon.Mode.Normal, QIcon.Mode.Selected):
            icon.addPixmap(pix, mode)
    return icon


def set_action_icon(button, name: str, size: int = 16, appearance: str | None = None) -> None:
    appearance = appearance or appearance_for(button)
    button.setProperty("camGlyph", name)
    button.setProperty("camGlyphSize", size)
    if appearance == PORCELAIN:
        ink = PORCELAIN_PRIMARY_INK if button.property("primary") else PORCELAIN_ICON
        tint = "#6555CC" if button.property("accent") else PORCELAIN_TINT
    else:
        magenta = button.property("signal") == "magenta"
        ink = ICON_PRIMARY if button.property("primary") else (VIOLET if magenta else ICON_NORMAL)
        tint = PINK if magenta else ICE
    button.setIcon(make_button_icon(name, ink, size, tint, appearance))
    button.setIconSize(QSize(size + 3, size))


def refresh_action_icons(widget) -> None:
    appearance = appearance_for(widget)
    for button in widget.findChildren(QAbstractButton):
        name = button.property("camGlyph")
        if name:
            set_action_icon(button, name, int(button.property("camGlyphSize")), appearance)


def apply_header_icons(window) -> None:
    appearance = appearance_for(window)
    for attr, name in HEADER_GLYPHS.items():
        set_action_icon(getattr(window, attr), name, appearance=appearance)
