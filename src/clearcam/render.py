"""Qt painting for Gerber primitives; no native or third-party CAM code.

Rendering pipeline (2026-11-15 performance/polarity refactor):

- Geometry is prebuilt once per layer (``LayerGeometry`` stored on
  ``Layer.render_cache``): QPainterPaths, shared QPens and a 2mm grid index.
  Per-frame work is only setPen/drawPath on cached objects -- no dataclass
  hashing, no per-draw QPen/QColor allocation.
- Each layer paints into a transparent ARGB32 image. Dark polarity (LPC)
  erases with ``CompositionMode_DestinationOut`` instead of overpainting a
  fake background colour, so in-layer polarity is exact and layers composite
  cleanly.
- The canvas keeps one cached bitmap per layer: pans blit the bitmap and
  repaint only the exposed strips; zooms repaint with grid-index viewport
  culling (a 4x view touches ~5% of the primitives).
"""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, floor, pi, sin

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF, QRegion, QTransform,
)

from .model import Aperture, Bounds, Draw, Layer, Point, arc_points
from .project import LAYER_COLORS, LAYER_ORDER, VIA_HOLE_COLOR

GRID_CELL_MM = 2.0
MIN_SCREEN_WIDTH = 1.5  # px; traces thinner than this are clamped at overview zoom


def point_path(points: list[Point] | tuple[Point, ...]) -> QPainterPath:
    path = QPainterPath()
    if points:
        path.moveTo(points[0].x, points[0].y)
        for p in points[1:]:
            path.lineTo(p.x, p.y)
    return path


def _aperture_boolean(a: QPainterPath, b: QPainterPath, *, subtract: bool = False) -> QPainterPath:
    """Qt flattens curves during boolean clipping. Do so in enlarged local
    coordinates, not at sub-millimetre pad size (which facets small thermals).
    """
    scale = QTransform().scale(1024.0, 1024.0)
    inverse = QTransform().scale(1/1024.0, 1/1024.0)
    aa, bb = scale.map(a), scale.map(b)
    return inverse.map(aa.subtracted(bb) if subtract else aa.united(bb))


def aperture_path(aperture: Aperture) -> QPainterPath:
    """Aperture at the origin, before rotation/translation."""
    shape = aperture.shape.upper()
    x, y = aperture.size_x, aperture.size_y_or_x
    path = QPainterPath()
    if shape == "C":
        path.addEllipse(QPointF(0, 0), x / 2, x / 2)
    elif shape in {"R", "RECT"}:
        path.addRect(QRectF(-x / 2, -y / 2, x, y))
    elif shape in {"O", "OBROUND"}:
        # A Gerber obround is the Minkowski sum of its axial centre segment
        # and a disk. The absolute rounded-rectangle radius works for both
        # orientations; hand-coded vertical half arcs previously bent inward.
        radius = min(x, y) / 2
        if radius > 0:
            path.addRoundedRect(QRectF(-x / 2, -y / 2, x, y), radius, radius,
                                Qt.SizeMode.AbsoluteSize)
    elif aperture.macro_preview:
        # Internal clear primitives subtract only from their own macro aperture.
        # The resulting filled path is then placed with the flash's layer polarity.
        for exposure, atom in aperture.macro_preview:
            pp=QPainterPath()
            if atom[0]=="T":
                _,outer,inner,gap,cx,cy,rot=atom
                pp.addEllipse(QPointF(cx,cy),outer/2,outer/2)
                hole=QPainterPath();hole.addEllipse(QPointF(cx,cy),inner/2,inner/2)
                pp=_aperture_boolean(pp,hole,subtract=True)
                if gap>0:
                    cuts=QPainterPath();cuts.addRect(QRectF(cx-outer,cy-gap/2,outer*2,gap))
                    vertical=QPainterPath();vertical.addRect(QRectF(cx-gap/2,cy-outer,gap,outer*2))
                    pp=_aperture_boolean(pp,cuts.united(vertical),subtract=True)
            elif atom[0]=="P":
                _,points,rot=atom
                pp.addPolygon(QPolygonF([QPointF(a,b) for a,b in points]));pp.closeSubpath()
            elif atom[0]=="R":
                _,width,height,cx,cy,rot=atom
                pp.addRect(QRectF(cx-width/2,cy-height/2,width,height))
            else:
                _,diam,cx,cy,rot=atom
                pp.addEllipse(QPointF(cx,cy),diam/2,diam/2)
            if rot:pp=QTransform().rotate(rot).map(pp)
            path=_aperture_boolean(path,pp,subtract=not exposure)
    elif aperture.macro_geometry:
        for atom in aperture.macro_geometry:
            pp=QPainterPath()
            if atom[0]=="P":
                _,points,rot=atom
                pp.addPolygon(QPolygonF([QPointF(a,b) for a,b in points]))
                pp.closeSubpath()
            elif atom[0]=="R":
                _,width,height,cx,cy,rot=atom
                pp.addRect(QRectF(cx-width/2,cy-height/2,width,height))
            else:
                _,diam,cx,cy,rot=atom
                pp.addEllipse(QPointF(cx,cy),diam/2,diam/2)
            if rot:
                pp=QTransform().rotate(rot).map(pp)
            path=_aperture_boolean(path,pp)
    elif shape == "P":
        vertices = max(3, aperture.polygon_vertices)
        # Standard Gerber has a vertex on +X at zero rotation. The caller
        # places/rotates this origin-centred template exactly once.
        polygon = QPolygonF([QPointF(x / 2 * cos(i * 2 * pi / vertices),
                                    x / 2 * sin(i * 2 * pi / vertices))
                             for i in range(vertices)])
        path.addPolygon(polygon)
        path.closeSubpath()
    else:
        # Aperture macro primitives require macro-specific evaluation. For now their
        # declared envelope is visible rather than silently dropping the object.
        path.addEllipse(QPointF(0, 0), max(x, 0.001) / 2, max(y, 0.001) / 2)
    if aperture.hole > 0:
        hole = QPainterPath()
        hole.addEllipse(QPointF(0, 0), aperture.hole / 2, aperture.hole / 2)
        path = _aperture_boolean(path,hole,subtract=True)
    return path


def convex_hull(points: list[QPointF]) -> QPolygonF:
    """Andrew's monotone chain; returns the hull clockwise in Qt's y-down frame."""
    pts = sorted(((p.x(), p.y()) for p in points))
    if len(pts) <= 2:
        return QPolygonF([QPointF(x, y) for x, y in pts])

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return QPolygonF([QPointF(x, y) for x, y in lower[:-1] + upper[:-1]])


def swept_path(aperture: Aperture, points: list[Point]) -> QPainterPath:
    """Area painted by a non-circular aperture moved along ``points``.

    RS-274X: a draw with a rectangular / oblong / polygon aperture paints the
    aperture swept along the path. For a convex aperture that Minkowski sum is
    the convex hull of the aperture translated to the path's sample points, so
    an axis-aligned segment with a square aperture yields the exact rectangle
    (how Altium/CAMtastic-style exports draw rectangular pads).
    """
    template = aperture_path(aperture).toFillPolygon()
    rotation = aperture.rotation
    placed: list[QPointF] = []
    for p in points:
        transform = QTransform()
        transform.translate(p.x, p.y)
        if rotation:
            transform.rotate(rotation)
        placed.extend(transform.map(q) for q in template)
    hull = convex_hull(placed)
    path = QPainterPath()
    path.addPolygon(hull)
    path.closeSubpath()
    return path


def draw_arc(draw: Draw) -> QPainterPath:
    if not draw.arc or draw.center is None:
        return point_path([draw.start, draw.end])
    return point_path(arc_points(draw.start, draw.end, draw.center, draw.clockwise))


@dataclass(slots=True)
class _Stroke:
    path: QPainterPath
    bounds: Bounds
    polarity: str
    pen_key: tuple[str, float]


@dataclass(slots=True)
class _Fill:
    """Flash or region: a pre-transformed filled path."""
    path: QPainterPath
    bounds: Bounds
    polarity: str
    anchor: Point | None = None  # flash centre, for measurement snapping
    via: bool = False            # drill hit classified as a via (过孔): AD "Via Holes" colour


class LayerGeometry:
    """Prebuilt paint data for one layer, cached on ``Layer.render_cache``."""

    def __init__(self, layer: Layer) -> None:
        self.color = QColor(LAYER_COLORS.get(layer.kind, "#79a8d8"))
        self.items: list[_Stroke | _Fill] = []
        self.pens: dict[tuple[str, float], QPen] = {}
        self.bounds: Bounds | None = None
        self._grid: dict[tuple[int, int], list[int]] = {}
        self._clamped: dict[tuple, QPen] = {}
        # Drill flashes of a 钻孔 layer, so the canvas can flag vias (过孔) after
        # the geometry is built without rebuilding it.
        self.drill_fills: list[tuple[_Fill, Point]] = []
        self.via_color = QColor(VIA_HOLE_COLOR)
        # Screen-space bitmap cache, managed by LayerRenderer.layer_image().
        self.bitmap: QImage | None = None
        self.bitmap_scale: float = 0.0
        self.bitmap_offset = QPointF()
        self.bitmap_mirrored: bool = False
        self.bitmap_sim: bool = False
        self.full_renders = 0  # instrumentation for regression tests
        self._build(layer)

    def _build(self, layer: Layer) -> None:
        items = self.items
        pens = self.pens
        grid = self._grid
        cell = GRID_CELL_MM
        left = bottom = float("inf")
        right = top = float("-inf")

        def index(uid: int, b: Bounds) -> None:
            nonlocal left, bottom, right, top
            if b.left < left:
                left = b.left
            if b.bottom < bottom:
                bottom = b.bottom
            if b.right > right:
                right = b.right
            if b.top > top:
                top = b.top
            for cx in range(floor(b.left / cell), floor(b.right / cell) + 1):
                for cy in range(floor(b.bottom / cell), floor(b.top / cell) + 1):
                    key = (cx, cy)
                    bucket = grid.get(key)
                    if bucket is None:
                        grid[key] = [uid]
                    else:
                        bucket.append(uid)

        width_memo: dict[int, float] = {}
        for draw in layer.draws:
            aperture = draw.aperture
            start, end = draw.start, draw.end
            if not aperture.is_round:
                # Rectangular / oblong / polygon pen: paint the swept area, not a
                # round stroke. This is what makes Altium-style "pad = short D01
                # with an R aperture" exports come out as rectangles.
                points = (arc_points(start, end, draw.center, draw.clockwise)
                          if draw.arc and draw.center is not None else [start, end])
                path = swept_path(aperture, points)
                rect = path.boundingRect()
                item_bounds = Bounds(rect.left(), rect.top(), rect.right(), rect.bottom())
                index(len(items), item_bounds)
                items.append(_Fill(path, item_bounds, draw.polarity))
                continue
            if not draw.arc and start == end:
                # A zero-length D01 is still a draw, not a pad/flash; its
                # visible image equals a flash of the circular aperture.
                # A zero-diameter draw has no exposure.
                point = Bounds.from_points((start,)).expand(max(0.0, aperture.size_x) / 2)
                path = QPainterPath()
                if aperture.size_x > 0:
                    path.addEllipse(QPointF(start.x, start.y), aperture.size_x / 2, aperture.size_x / 2)
                index(len(items), point)
                items.append(_Fill(path, point, draw.polarity))
                continue
            ap_id = id(aperture)
            width = width_memo.get(ap_id)
            if width is None:
                width = aperture.size_x if aperture.size_x > 0.001 else 0.001
                width_memo[ap_id] = width
            if draw.arc and draw.center is not None:
                points = arc_points(start, end, draw.center, draw.clockwise)
                path = point_path(points)
                b = Bounds.from_points(points)
            else:
                path = QPainterPath()
                path.moveTo(start.x, start.y)
                path.lineTo(end.x, end.y)
                b = Bounds(min(start.x, end.x), min(start.y, end.y),
                           max(start.x, end.x), max(start.y, end.y))
            half = width / 2
            item_bounds = Bounds(b.left - half, b.bottom - half, b.right + half, b.top + half)
            key = (draw.polarity, round(width, 6))
            if key not in pens:
                pen = QPen(QColor(Qt.GlobalColor.white) if draw.polarity == "C" else self.color)
                pen.setWidthF(width)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                pens[key] = pen
            uid = len(items)
            items.append(_Stroke(path, item_bounds, draw.polarity, key))
            if item_bounds.left < left:
                left = item_bounds.left
            if item_bounds.bottom < bottom:
                bottom = item_bounds.bottom
            if item_bounds.right > right:
                right = item_bounds.right
            if item_bounds.top > top:
                top = item_bounds.top
            cx = floor(item_bounds.left / cell)
            cy = floor(item_bounds.bottom / cell)
            if item_bounds.right < (cx + 1) * cell and item_bounds.top < (cy + 1) * cell:
                grid_key = (cx, cy)
                bucket = grid.get(grid_key)
                if bucket is None:
                    grid[grid_key] = [uid]
                else:
                    bucket.append(uid)
            else:
                for gx in range(cx, floor(item_bounds.right / cell) + 1):
                    for gy in range(cy, floor(item_bounds.top / cell) + 1):
                        grid_key = (gx, gy)
                        bucket = grid.get(grid_key)
                        if bucket is None:
                            grid[grid_key] = [uid]
                        else:
                            bucket.append(uid)
        templates = {}
        for flash in layer.flashes:
            aid = id(flash.aperture)
            path = templates.get(aid)
            if path is None:
                path = aperture_path(flash.aperture)
                templates[aid] = path
            transform = QTransform().translate(flash.center.x, flash.center.y)
            if flash.aperture.rotation:
                transform.rotate(flash.aperture.rotation)
            item_bounds = Bounds.from_points((flash.center,)).expand(flash.aperture.max_radius)
            index(len(items), item_bounds)
            fill = _Fill(transform.map(path), item_bounds, flash.polarity, flash.center)
            if layer.kind == "钻孔":
                self.drill_fills.append((fill, flash.center))
            items.append(fill)
        for region in layer.regions:
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            for contour in region.contours:
                if len(contour) >= 3:
                    path.addPolygon(QPolygonF([QPointF(p.x, p.y) for p in contour]))
                    path.closeSubpath()
            item_bounds = Bounds.from_points(p for contour in region.contours for p in contour)
            if item_bounds is None:
                continue
            index(len(items), item_bounds)
            items.append(_Fill(path, item_bounds, region.polarity))
        if layer.native_paint_order is not None and len(items) == layer.object_count:
            try:
                order = layer.verified_paint_order()
            except ValueError:
                # A consumer may make an unordered filtered preview; the
                # export path still rejects an invalid exposure sequence.
                order = None
            if order is not None:
                offsets = [0, len(layer.draws), len(layer.draws)+len(layer.flashes)]
                native = []
                for kind in order:
                    native.append(offsets[kind])
                    offsets[kind] += 1
                if any(old != new for new, old in enumerate(native)):
                    reordered = [items[i] for i in native]
                    labels = [0] * len(native)
                    for new, old in enumerate(native):
                        labels[old] = new
                    for ids in grid.values():
                        ids[:] = [labels[old] for old in ids]
                    self.items = reordered
        self.bounds = Bounds(left, bottom, right, top) if items else None

    def mark_vias(self, points: set[tuple[float, float]]) -> bool:
        """Flag drill flashes whose centre is in ``points`` as vias (过孔).

        Returns True when any flag changed, so the caller can drop the cached
        bitmap (the via hits are painted in the AD "Via Holes" colour)."""
        changed = False
        for fill, centre in self.drill_fills:
            flag = (round(centre.x, 4), round(centre.y, 4)) in points
            if flag != fill.via:
                fill.via = flag
                changed = True
        return changed

    def visible_items(self, rect: Bounds) -> list[int] | None:
        """Item uids intersecting a board-space rect, in paint order.

        ``None`` means "everything" (the rect covers the whole layer), which
        lets the fit view skip per-item membership checks entirely.
        """
        if self.bounds is None:
            return []
        if (rect.left <= self.bounds.left and rect.right >= self.bounds.right
                and rect.bottom <= self.bounds.bottom and rect.top >= self.bounds.top):
            return None
        cell = GRID_CELL_MM
        seen: set[int] = set()
        for cx in range(floor(rect.left / cell), floor(rect.right / cell) + 1):
            for cy in range(floor(rect.bottom / cell), floor(rect.top / cell) + 1):
                seen.update(self._grid.get((cx, cy), ()))
        return sorted(seen)

    def effective_pens(self, scale: float,
                       min_width: float = MIN_SCREEN_WIDTH) -> dict[tuple[str, float], QPen]:
        """Cosmetic pens sized in device pixels (>= ``min_width``).

        Cosmetic pens stroke ~2.5x faster than transform-scaled pens on dense
        hatch copper (measured 0.10s vs 0.26s for an 18.5k-item 4x viewport).
        ``min_width=0`` keeps the true geometric width (simulation mode): the
        HQDFM binary draws traces as filled OpenGL quads with no line-width
        clamp, so sub-pixel silk must not be fattened to 1.5 px.
        """
        result: dict[tuple[str, float], QPen] = {}
        for key, pen in self.pens.items():
            width = max(pen.widthF() * scale, min_width)
            if width <= 0.0:
                width = 0.01  # QPen width 0 means "1px cosmetic"; keep fractional
            cache_key = (key, round(width, 3))
            effective = self._clamped.get(cache_key)
            if effective is None:
                effective = QPen(pen)
                effective.setCosmetic(True)
                effective.setWidthF(width)
                self._clamped[cache_key] = effective
            result[key] = effective
        if len(self._clamped) > 512:
            self._clamped.clear()
        return result


class LayerRenderer:
    """Builds per-layer geometry and paints layers into transparent images."""

    def clear(self) -> None:
        # Geometry and bitmaps live on Layer.render_cache; a new Board brings
        # fresh Layer objects, so there is nothing global to invalidate.
        pass

    def geometry(self, layer: Layer) -> LayerGeometry:
        geom = layer.render_cache
        if not isinstance(geom, LayerGeometry):
            geom = LayerGeometry(layer)
            layer.render_cache = geom
        return geom

    def paint_image(self, image: QImage, geom: LayerGeometry, scale: float,
                    offset: QPointF, clip: QRegion | None = None,
                    cull: Bounds | None = None, mirrored: bool = False,
                    antialias: bool = True,
                    min_width: float = MIN_SCREEN_WIDTH) -> None:
        """Paint the layer into a transparent image with true polarity.

        ``offset`` is the screen position of board origin (0, 0); the board
        Y axis points up. ``mirrored`` flips the board X axis (left-right).
        ``cull`` limits painting to a board-space rect. ``min_width=0`` keeps
        true geometric widths (simulation mode), matching HQDFM's OpenGL quads.
        """
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, antialias)
        if clip is not None:
            painter.setClipRegion(clip)
        painter.translate(offset)
        painter.scale(-scale if mirrored else scale, -scale)
        pens = geom.effective_pens(scale, min_width)
        order = geom.visible_items(cull) if cull is not None else None
        indices = range(len(geom.items)) if order is None else order
        items = geom.items
        draw_path = painter.drawPath
        set_pen = painter.setPen
        set_brush = painter.setBrush
        set_mode = painter.setCompositionMode
        source_over = QPainter.CompositionMode.CompositionMode_SourceOver
        destination_out = QPainter.CompositionMode.CompositionMode_DestinationOut
        no_brush = Qt.BrushStyle.NoBrush
        no_pen = Qt.PenStyle.NoPen
        polarity: str | None = None
        pen_key: tuple | None = None
        filled = False
        current_brush: tuple | None = None
        color = geom.color
        erase_brush = QColor(Qt.GlobalColor.white)
        for uid in indices:
            item = items[uid]
            if item.polarity != polarity:
                polarity = item.polarity
                set_mode(destination_out if polarity == "C" else source_over)
            if type(item) is _Stroke:
                if filled:
                    set_brush(no_brush)
                    filled = False
                    current_brush = None
                if item.pen_key != pen_key:
                    pen_key = item.pen_key
                    set_pen(pens[pen_key])
            else:
                if not filled:
                    set_pen(no_pen)
                    filled = True
                    pen_key = None
                brush_key = (polarity, item.via)
                if brush_key != current_brush:
                    set_brush(erase_brush if polarity == "C" else (geom.via_color if item.via else color))
                    current_brush = brush_key
            draw_path(item.path)
        painter.end()

    def layer_image(self, layer: Layer, size: QSize, scale: float,
                    offset: QPointF, mirrored: bool = False,
                    sim: bool = False) -> tuple[QImage, QPointF]:
        """Cached screen-space bitmap of one layer.

        Returns ``(bitmap, rendered_offset)``; the caller composites the bitmap
        at ``offset - rendered_offset`` (a sub-pixel residual after pans).
        Same-scale pans blit the cached bitmap and repaint only exposed strips.
        Toggling ``mirrored`` or ``sim`` invalidates the cache. ``sim=True``
        keeps true geometric widths (no 1.5 px clamp): the HQDFM binary draws
        traces as filled OpenGL quads with no line-width clamp. Antialiasing
        stays on — measured against the 125%-DPI reference screenshot, aliased
        rendering scores no better (the screenshot's own scaling blur dominates
        edge error), while removing the width clamp helps slightly.
        """
        geom = self.geometry(layer)
        bitmap = geom.bitmap
        if (bitmap is None or bitmap.size() != size or geom.bitmap_scale != scale
                or geom.bitmap_mirrored != mirrored or geom.bitmap_sim != sim):
            bitmap = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
            bitmap.fill(Qt.GlobalColor.transparent)
            cull = self._viewport_bounds(size, scale, offset, mirrored=mirrored)
            self.paint_image(bitmap, geom, scale, offset, cull=cull, mirrored=mirrored,
                             antialias=True, min_width=0.0 if sim else MIN_SCREEN_WIDTH)
            geom.bitmap = bitmap
            geom.bitmap_scale = scale
            geom.bitmap_offset = QPointF(offset)
            geom.bitmap_mirrored = mirrored
            geom.bitmap_sim = sim
            geom.full_renders += 1
            return bitmap, geom.bitmap_offset
        delta = offset - geom.bitmap_offset
        dx, dy = round(delta.x()), round(delta.y())
        if dx or dy:
            shifted = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
            shifted.fill(Qt.GlobalColor.transparent)
            blit = QPainter(shifted)
            blit.drawImage(dx, dy, bitmap)
            blit.end()
            bitmap = shifted
            geom.bitmap_offset = QPointF(geom.bitmap_offset.x() + dx, geom.bitmap_offset.y() + dy)
            width, height = size.width(), size.height()
            strips: list[QRect] = []
            if dx > 0:
                strips.append(QRect(0, 0, dx, height))
            elif dx < 0:
                strips.append(QRect(width + dx, 0, -dx, height))
            if dy > 0:
                strips.append(QRect(0, 0, width, dy))
            elif dy < 0:
                strips.append(QRect(0, height + dy, width, -dy))
            painted = QRegion()
            for rect in strips:
                clip = QRegion(rect).subtracted(painted)
                if clip.isEmpty():
                    continue
                cull = self._viewport_bounds(rect.size(), scale, geom.bitmap_offset,
                                             origin=QPointF(rect.x(), rect.y()),
                                             mirrored=geom.bitmap_mirrored)
                self.paint_image(bitmap, geom, scale, geom.bitmap_offset, clip=clip,
                                 cull=cull, mirrored=geom.bitmap_mirrored,
                                 min_width=0.0 if sim else MIN_SCREEN_WIDTH)
                painted = painted.united(QRegion(rect))
            geom.bitmap = bitmap
        return bitmap, geom.bitmap_offset

    @staticmethod
    def _viewport_bounds(size: QSize, scale: float, offset: QPointF,
                         origin: QPointF | None = None, mirrored: bool = False) -> Bounds:
        """Board-space rect of a screen rect, padded by the clamped pen width."""
        x0 = origin.x() if origin is not None else 0.0
        y0 = origin.y() if origin is not None else 0.0
        pad = MIN_SCREEN_WIDTH / max(scale, 1e-6) + 1e-6
        if mirrored:
            left = (offset.x() - x0 - size.width()) / scale - pad
            right = (offset.x() - x0) / scale + pad
        else:
            left = (x0 - offset.x()) / scale - pad
            right = (x0 + size.width() - offset.x()) / scale + pad
        top = (offset.y() - y0) / scale + pad
        bottom = (offset.y() - y0 - size.height()) / scale - pad
        return Bounds(left, bottom, right, top)


def sort_layers(layers: list[Layer]) -> list[Layer]:
    return sorted(layers, key=lambda layer: (LAYER_ORDER.get(layer.kind, 99), layer.name.lower()))