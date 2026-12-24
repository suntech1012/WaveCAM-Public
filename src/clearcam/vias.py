"""Classify drill hits as vias (过孔) versus through-hole pads (插件孔).

Gerber carries no "via" flag -- only a drill hit plus copper. Two physical
facts separate them, both checked here:

* a component (through-hole) pad is **exposed**: the solder-mask opening around
  the hole is at least as large as the hole, so the ring is visible/copper;
* a via is typically **tented** (mask opening smaller than the hole, or none),
  and its drill is small (AD's default via drill is 0.5-0.6 mm; component pins
  are rarely drilled below ~0.8 mm).

Rule: a hit is a via when it has a copper annular ring on a copper layer AND
either (a) the mask does not expose the ring, or (b) the drill is <= 0.6 mm.
Hits with no copper (NPTH / mounting holes) stay pad holes.

Deterministic, pure geometry, grid-indexed so it stays fast on large boards.
"""

from __future__ import annotations

from math import floor, hypot

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF, QTransform

from .model import Board, Flash, Layer, Point
from .render import aperture_path

DRILL_KIND = "钻孔"
COPPER_KINDS = ("顶层线路", "底层线路", "顶层焊盘", "底层焊盘", "内层线路")
MASK_KINDS = ("顶层阻焊", "底层阻焊")
VIA_MAX_DRILL_MM = 0.6      # AD default via drill 0.5-0.6 mm; component pins rarely below ~0.8
EXPOSE_MARGIN_MM = 0.05     # the opening must reach this far outside the hole
CELL_MM = 2.0


def _flash_polygon(flash: Flash) -> QPolygonF:
    transform = QTransform().translate(flash.center.x, flash.center.y)
    if flash.aperture.rotation:
        transform.rotate(flash.aperture.rotation)
    return transform.map(aperture_path(flash.aperture)).toFillPolygon()


class _CoverIndex:
    """Grid of primitive polygons / segments for point coverage queries.

    ``skip_round_draws`` leaves out ordinary round-pen traces: a copper annular
    ring is always a flash or a non-circular pen (how Altium-style exports draw
    pads), and skipping the hundreds of thousands of traces keeps index build
    time flat on large boards. Mask layers keep everything (hatch-style masks
    consist of round draws)."""

    def __init__(self, layers: list[Layer], skip_round_draws: bool = False) -> None:
        self.layers = layers
        self._skip_round = skip_round_draws
        self._grid: dict[tuple[int, int], list[tuple[str, object]]] = {}
        self._polys: dict[int, QPolygonF] = {}
        self._insert(layers)

    def _add(self, key: tuple[str, object], left: float, bottom: float, right: float, top: float) -> None:
        for cx in range(floor(left / CELL_MM), floor(right / CELL_MM) + 1):
            for cy in range(floor(bottom / CELL_MM), floor(top / CELL_MM) + 1):
                self._grid.setdefault((cx, cy), []).append(key)

    def _insert(self, layers: list[Layer]) -> None:
        for layer in layers:
            for flash in layer.flashes:
                if flash.polarity != "D":
                    continue
                poly = _flash_polygon(flash)
                pid = len(self._polys)
                self._polys[pid] = poly
                r = self._polys[pid].boundingRect()
                self._add(("poly", pid), r.left(), r.top(), r.right(), r.bottom())
            for region in layer.regions:
                if region.polarity != "D" or not region.contours:
                    continue
                poly = QPolygonF([QPointF(p.x, p.y) for p in region.contours[0]])
                pid = len(self._polys)
                self._polys[pid] = poly
                r = poly.boundingRect()
                self._add(("poly", pid), r.left(), r.top(), r.right(), r.bottom())
            for draw in layer.draws:
                if draw.polarity != "D" or draw.arc:
                    continue
                if self._skip_round and draw.aperture.is_round:
                    continue
                half = draw.aperture.size_x / 2
                self._add(("seg", (draw.start.x, draw.start.y, draw.end.x, draw.end.y, half)),
                          min(draw.start.x, draw.end.x) - half, min(draw.start.y, draw.end.y) - half,
                          max(draw.start.x, draw.end.x) + half, max(draw.start.y, draw.end.y) + half)

    def covers(self, p: QPointF) -> bool:
        cell = (floor(p.x() / CELL_MM), floor(p.y() / CELL_MM))
        for kind, ref in self._grid.get(cell, ()):
            if kind == "poly":
                if self._polys[ref].containsPoint(p, Qt.FillRule.WindingFill):
                    return True
            else:
                ax, ay, bx, by, half = ref
                dx, dy = bx - ax, by - ay
                length2 = dx * dx + dy * dy
                t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p.x() - ax) * dx + (p.y() - ay) * dy) / length2))
                if hypot(p.x() - (ax + t * dx), p.y() - (ay + t * dy)) <= half:
                    return True
        return False


def classify_vias(board: Board) -> set[tuple[float, float]]:
    """Return the (x, y) -- rounded to 1e-4 mm -- of drill hits that are vias."""
    drills = [layer for layer in board.layers if layer.kind == DRILL_KIND]
    if not drills:
        return set()
    copper = _CoverIndex([layer for layer in board.layers if layer.kind in COPPER_KINDS], skip_round_draws=True)
    masks = [layer for layer in board.layers if layer.kind in MASK_KINDS]
    mask = _CoverIndex(masks) if masks else None
    vias: set[tuple[float, float]] = set()
    for layer in drills:
        for flash in layer.flashes:
            if flash.polarity != "D":
                continue
            c = flash.center
            point = QPointF(c.x, c.y)
            if not copper.covers(point):
                continue                                        # NPTH / mounting hole -> pad hole
            drill = flash.aperture.size_x
            if drill <= VIA_MAX_DRILL_MM:
                vias.add((round(c.x, 4), round(c.y, 4)))
                continue
            if mask is None:
                continue                                        # no mask data: cannot tell, keep pad colour
            reach = drill / 2 + EXPOSE_MARGIN_MM
            exposed = all(mask.covers(QPointF(c.x + dx, c.y + dy)) for dx, dy in
                          ((reach, 0.0), (-reach, 0.0), (0.0, reach), (0.0, -reach)))
            if not exposed:                                     # ring covered by mask -> tented via
                vias.add((round(c.x, 4), round(c.y, 4)))
    return vias


def is_via_point(points: set[tuple[float, float]], p: Point) -> bool:
    return (round(p.x, 4), round(p.y, 4)) in points
