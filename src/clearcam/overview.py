"""Full-geometry batch raster for dense fit-to-board layers.

The interactive renderer can build its spatial index later, if a detailed
view or measurement actually needs it. Every polygon, stroke and flash is
still drawn in the same operation order and with the same layer colours.
"""
from PySide6.QtCore import QLineF, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF, QTransform

from .model import arc_points
from .project import LAYER_COLORS
from .render import LayerRenderer, aperture_path, point_path, swept_path


def raster_overview(layer, size, scale, offset, mirrored, *, compare_mode=False):
    # A grouped fast draw pass cannot preserve dark/clear operations across
    # primitive types (a pad flashed after a cut-out would be erased again).
    # Likewise a circular zero-length draw needs explicit disk rendering.
    # Delegate only these cases to the existing exact-order renderer; ordinary
    # dense positive traces keep the fast path.
    if layer.paint_order_required() or any(d.aperture.is_round and not d.arc and d.start == d.end for d in layer.draws):
        image, _ = LayerRenderer().layer_image(layer, size, scale, offset,
                                               mirrored=mirrored, sim=compare_mode)
        return image
    # Cap the dense overview raster to around 760 logical pixels on its long side.
    # Use one aspect-preserving scale for geometry and for compositing it back.
    # Interactive inspection and simulation do not use this raster.
    ratio = min(1.0, 760 / max(1, size.width(), size.height())) if len(layer.draws) >= 50000 and not compare_mode else 1.0
    base_size = size
    if ratio < 1.0:
        size = QSize(round(size.width() * ratio), round(size.height() * ratio))
        offset = QPointF(offset.x() * ratio, offset.y() * ratio)
        scale *= ratio
    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    color = QColor(LAYER_COLORS.get(layer.kind, "#79a8d8"))
    white = QColor(Qt.GlobalColor.white)
    matrix_x = -scale if mirrored else scale
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.translate(offset)
        painter.scale(matrix_x, -scale)
        source = QPainter.CompositionMode.CompositionMode_SourceOver
        erase = QPainter.CompositionMode.CompositionMode_DestinationOut
        cap = Qt.PenCapStyle.RoundCap
        join = Qt.PenJoinStyle.RoundJoin
        no_pen = Qt.PenStyle.NoPen
        no_brush = Qt.BrushStyle.NoBrush
        lines = []
        pens = {}
        running = None
        draw_lines = painter.drawLines
        stroke = painter.drawPath
        def state(polarity, ap=None):
            painter.setCompositionMode(erase if polarity == "C" else source)
            ink = white if polarity == "C" else color
            if ap is None:
                painter.setPen(no_pen)
                painter.setBrush(ink)
            else:
                key = (polarity, ap.size_x)
                pen = pens.get(key)
                if pen is None:
                    pen = QPen(ink)
                    pen.setCosmetic(True)
                    pen.setWidthF(max(.01 if compare_mode else 1.0, max(ap.size_x, .001) * scale))
                    pen.setCapStyle(cap)
                    pen.setJoinStyle(join)
                    pens[key] = pen
                painter.setBrush(no_brush)
                painter.setPen(pen)
        for d in layer.draws:
            ap = d.aperture
            a,b = d.start,d.end
            rounded = ap.is_round
            if rounded and (not d.arc or d.center is None):
                key = (d.polarity, ap.size_x)
                if key != running:
                    if lines:
                        draw_lines(lines)
                        lines.clear()
                    state(d.polarity, ap)
                    running = key
                lines.append(QLineF(a.x,a.y,b.x,b.y))
                if len(lines) == 4096:
                    draw_lines(lines)
                    lines.clear()
                continue
            if lines:
                draw_lines(lines)
                lines.clear()
            running = None
            pts = arc_points(a,b,d.center,d.clockwise) if d.arc and d.center is not None else [a,b]
            state(d.polarity, ap if rounded else None)
            stroke(point_path(pts) if rounded else swept_path(ap,pts))
        if lines:
            draw_lines(lines)
        cur = None
        apertures = {}
        for f in layer.flashes:
            if f.polarity != cur:
                state(f.polarity)
                cur = f.polarity
            key = id(f.aperture)
            base = apertures.get(key)
            if base is None:
                base = aperture_path(f.aperture)
                if f.aperture.rotation:
                    base = QTransform().rotate(f.aperture.rotation).map(base)
                apertures[key] = base
            stroke(base.translated(f.center.x, f.center.y))
        for r in layer.regions:
            if r.polarity != cur:
                state(r.polarity)
                cur = r.polarity
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            for contour in r.contours:
                if len(contour) >= 3:
                    path.addPolygon(QPolygonF([QPointF(pt.x,pt.y) for pt in contour]))
                    path.closeSubpath()
            stroke(path)
    return image.scaled(base_size, Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation) if ratio < 1.0 else image
