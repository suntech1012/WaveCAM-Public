"""Geometry primitives shared by parsers, renderers and DFM checks.

All public coordinates and dimensions are millimetres.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import atan2, ceil, cos, hypot, pi, sin
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True, slots=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class Bounds:
    left: float
    bottom: float
    right: float
    top: float

    @classmethod
    def from_points(cls, points: Iterable[Point]) -> "Bounds | None":
        points = list(points)
        if not points:
            return None
        return cls(
            min(p.x for p in points), min(p.y for p in points),
            max(p.x for p in points), max(p.y for p in points),
        )

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.top - self.bottom

    def union(self, other: "Bounds | None") -> "Bounds":
        if other is None:
            return self
        return Bounds(min(self.left, other.left), min(self.bottom, other.bottom),
                      max(self.right, other.right), max(self.top, other.top))

    def expand(self, margin: float) -> "Bounds":
        return Bounds(self.left - margin, self.bottom - margin,
                      self.right + margin, self.top + margin)


@dataclass(frozen=True, slots=True)
class Aperture:
    code: int
    shape: str
    size_x: float
    size_y: float | None = None
    hole: float = 0.0
    rotation: float = 0.0
    polygon_vertices: int = 0
    macro_name: str | None = None
    macro_parameters: tuple[float, ...] = ()
    macro_geometry: tuple[tuple, ...] = ()
    pad_function: str = ""
    # Radial outer bound only. Never a substitute flash or an export capability.
    keepout_radius: float | None = None
    # Certified original millimetre parameter macro records, not placeholders.
    macro_records: tuple[str, ...] = ()
    # Display-only ordered macro primitives. Kept apart from certified positive
    # macro_geometry so DFM, panel writer and model matching cannot trust them.
    macro_preview: tuple[tuple, ...] = ()

    @property
    def size_y_or_x(self) -> float:
        return self.size_x if self.size_y is None else self.size_y

    @property
    def max_radius(self) -> float:
        if self.shape.lower() in {"r", "rect"} or self.macro_geometry:
            return hypot(self.size_x, self.size_y_or_x) / 2
        if self.shape.lower() in {"o", "obround"}:
            return max(self.size_x, self.size_y_or_x) / 2
        return max(self.size_x, self.size_y_or_x) / 2

    @property
    def is_round(self) -> bool:
        """True when a round pen renders this aperture exactly (plain circle)."""
        return self.shape.upper() == "C" and self.hole <= 0


@dataclass(frozen=True, slots=True)
class Draw:
    start: Point
    end: Point
    aperture: Aperture
    arc: bool = False
    clockwise: bool = False
    center: Point | None = None
    polarity: str = "D"


@dataclass(frozen=True, slots=True)
class Flash:
    center: Point
    aperture: Aperture
    polarity: str = "D"
    # Optional explicit Gerber object attributes. Never inferred from geometry.
    component_ref: str = ""
    pin_number: str = ""
    net_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Region:
    contours: tuple[tuple[Point, ...], ...]
    polarity: str = "D"


@dataclass(slots=True)
class Layer:
    name: str
    kind: str
    source: Path | None = None
    display_name: str = ""  # AD20-style presentation name; empty -> fall back to name
    draws: list[Draw] = field(default_factory=list)
    flashes: list[Flash] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
    visible: bool = True
    negative: bool = False
    warnings: list[str] = field(default_factory=list)
    # Opaque renderer-owned cache (prebuilt paths / spatial index / layer bitmap).
    # Kept untyped so the geometry model stays free of Qt imports.
    render_cache: object | None = field(default=None, repr=False, compare=False)
    # Opaque simulation-view cache (board-space routed-away polygons).
    sim_cache: object | None = field(default=None, repr=False, compare=False)
    # Opaque simulation-view cache (board-space *material* polygons derived
    # from a panel's mechanical cut layer).
    sim_material_cache: object | None = field(default=None, repr=False, compare=False)
    sim_unit_cache: object | None = field(default=None, repr=False, compare=False)
    sim_rail_cache: object | None = field(default=None, repr=False, compare=False)
    sim_open_cache: object | None = field(default=None, repr=False, compare=False)
    sim_cutout_cache: object | None = field(default=None, repr=False, compare=False)
    sim_scaffold_cache: object | None = field(default=None, repr=False, compare=False)
    sim_jlc_rout_cache: object | None = field(default=None, repr=False, compare=False)
    sim_route_context: str = ""
    # (object-count snapshot, computed bounds); invalidated when lists grow.
    _bounds_snapshot: tuple | None = field(default=None, repr=False, compare=False)
    file_function: tuple[str, ...] = ()
    copper_level: int | None = None
    drill_span: tuple[int, int] | None = None
    drill_depth: str = ""  # through, blind, buried; empty means legacy unspecified
    drill_plated: bool | None = None
    # Verified same-job Altium drill report evidence (review-only).
    reported_drill_plating: dict[int, bool] = field(default_factory=dict, repr=False, compare=False)
    native_drill_plating: dict[int, bool | None] = field(default_factory=dict, repr=False, compare=False)
    native_drill_function: dict[int, str] = field(default_factory=dict, repr=False, compare=False)
    native_drill_dialect: str = ""
    reported_drill_through: bool = False
    # Native Gerber exposure chronology when clear polarity is present.
    # Each byte consumes the next draw (0), flash (1), or region (2).
    native_paint_order: bytes | bytearray | None = field(default=None, repr=False, compare=False)

    file_polarity: str = ""
    x3_components: list[Component] = field(default_factory=list, repr=False, compare=False)
    explicit_empty_paste: bool = False
    explicit_empty_legend: bool = False

    def paint_order_required(self) -> bool:
        """Grouping by primitive type is unsafe if opposite polarities cross types."""
        earlier: set[str] = set()
        for items in (self.draws, self.flashes, self.regions):
            polarities = {obj.polarity for obj in items}
            if ("C" in polarities and "D" in earlier) or ("D" in polarities and "C" in earlier):
                return True
            earlier.update(polarities)
        return False

    def verified_paint_order(self) -> bytes | bytearray | None:
        order = self.native_paint_order
        counts = (len(self.draws), len(self.flashes), len(self.regions))
        if order is not None and (len(order) != sum(counts)
                                  or any(order.count(bytes((i,))) != n for i, n in enumerate(counts))):
            raise ValueError(f"{self.name} 的原始光绘顺序不完整，不能保真导出")
        return order

    @property
    def bounds(self) -> Bounds | None:
        key = (len(self.draws), len(self.flashes), len(self.regions))
        cached = self._bounds_snapshot
        if cached is not None and cached[0] == key:
            return cached[1]
        left = bottom = float("inf")
        right = top = float("-inf")
        radii: dict[int, float] = {}
        for draw in self.draws:
            aid = id(draw.aperture)
            radius = radii.get(aid)
            if radius is None:
                radius = radii[aid] = draw.aperture.max_radius
            if draw.arc and draw.center is not None:
                expanded = hypot(draw.start.x - draw.center.x, draw.start.y - draw.center.y) + radius
                b = Bounds.from_points(arc_bounds_points(draw)).expand(expanded)
                left = min(left, b.left); right = max(right, b.right)
                bottom = min(bottom, b.bottom); top = max(top, b.top)
            else:
                ax, ay = draw.start.x, draw.start.y
                bx, by = draw.end.x, draw.end.y
                lo, hi = (ax,bx) if ax <= bx else (bx,ax)
                low, high = (ay,by) if ay <= by else (by,ay)
                if lo-radius < left: left = lo-radius
                if hi+radius > right: right = hi+radius
                if low-radius < bottom: bottom = low-radius
                if high+radius > top: top = high+radius
        for flash in self.flashes:
            radius = radii.get(id(flash.aperture))
            if radius is None:
                radius = radii[id(flash.aperture)] = flash.aperture.max_radius
            x, y = flash.center.x, flash.center.y
            left = min(left, x-radius); right = max(right, x+radius)
            bottom = min(bottom, y-radius); top = max(top, y+radius)
        for region in self.regions:
            for contour in region.contours:
                for pt in contour:
                    if pt.x < left: left = pt.x
                    if pt.y < bottom: bottom = pt.y
                    if pt.x > right: right = pt.x
                    if pt.y > top: top = pt.y
        result = Bounds(left, bottom, right, top) if left <= right else None
        self._bounds_snapshot = (key, result)
        return result

    @property
    def object_count(self) -> int:
        return len(self.draws) + len(self.flashes) + len(self.regions)


@dataclass(slots=True)
class Component:
    """A placed component from a centroid / Pick&Place file (millimetres)."""
    refdes: str
    x: float
    y: float
    rotation: float = 0.0
    side: str = "top"  # top | bottom
    comment: str = ""
    # Verified rectangular body, board top-view coordinates only.
    body: tuple[str, float, float, float] | None = None
    placement_source: str = ""
    rotation_known: bool = True
    footprint: str = ""
    mount_type: str = ""  # explicit design attribute, not a verified physical part
    part_number: str = ""  # source design part ID, not necessarily manufacturer part number
    mirrored: bool | None = None
    do_not_populate: bool | None = None


@dataclass(slots=True)
class Board:
    name: str = "未命名"
    layers: list[Layer] = field(default_factory=list)
    components: list[Component] = field(default_factory=list)
    centroid_source: str = ""  # path of the loaded centroid file, if any
    preview_only_reason: str = ""
    production_export_reason: str = ""  # export-only limitation; not a geometry proof failure
    reported_sim_profile: Layer | None = field(default=None, repr=False, compare=False)
    archive_source: Path | None = field(default=None, repr=False, compare=False)
    # Explicitly confirmed, closed production profile local to this Board.
    # It is review-only, never used to rewrite production Gerber exports.
    confirmed_dfm_profile: Layer | None = field(default=None, repr=False, compare=False)
    reported_pad_masters: dict[str, Layer] = field(default_factory=dict, repr=False, compare=False)
    reported_design_rules: list[dict] = field(default_factory=list, repr=False, compare=False)
    reported_bom: dict | None = field(default=None, repr=False, compare=False)
    reported_archive_evidence: list[dict] = field(default_factory=list, repr=False, compare=False)
    reported_job: dict | None = field(default=None, repr=False, compare=False)
    reported_odb_pins: dict | None = field(default=None, repr=False, compare=False)
    reported_odb_features: dict | None = field(default=None, repr=False, compare=False)
    reported_odb_smd: dict | None = field(default=None, repr=False, compare=False)
    explicit_empty_paste: dict[str,str] = field(default_factory=dict, repr=False, compare=False)
    explicit_empty_legend: dict[str,str] = field(default_factory=dict, repr=False, compare=False)

    @property
    def bounds(self) -> Bounds | None:
        result: Bounds | None = None
        for layer in self.layers:
            result = layer.bounds if result is None else result.union(layer.bounds)
        return result

    @property
    def object_count(self) -> int:
        return sum(layer.object_count for layer in self.layers)


def arc_points(start: Point, end: Point, center: Point, clockwise: bool,
               single_quadrant: bool = False) -> list[Point]:
    """Tessellate a G02/G03 arc in board coordinates (Y upwards)."""
    radius = hypot(start.x - center.x, start.y - center.y)
    a0 = atan2(start.y - center.y, start.x - center.x)
    a1 = atan2(end.y - center.y, end.x - center.x)
    if clockwise:
        sweep = a0 - a1
        while sweep <= 1e-10:
            sweep += 2 * pi
        if single_quadrant:
            sweep = min(sweep, pi / 2)
        step = -1.0
    else:
        sweep = a1 - a0
        while sweep <= 1e-10:
            sweep += 2 * pi
        if single_quadrant:
            sweep = min(sweep, pi / 2)
        step = 1.0
    count = max(2, ceil(abs(sweep) / (pi / 90)))
    return [center if i == 0 and radius == 0 else Point(
        center.x + radius * cos(a0 + step * sweep * i / count),
        center.y + radius * sin(a0 + step * sweep * i / count),
    ) for i in range(count + 1)]


def arc_bounds_points(draw: Draw) -> list[Point]:
    if draw.center is None:
        return [draw.start, draw.end]
    return arc_points(draw.start, draw.end, draw.center, draw.clockwise)
