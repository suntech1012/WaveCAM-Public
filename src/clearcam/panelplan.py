"""PCB panel planning: one source of geometry for UI, preview and CAM review.

Millimetres; Y up. Profiles use the centre of the outline stroke. A generated
slot is explicit cutter sweeps, NOT the board's outer contour or a V-score.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, cos, hypot, isfinite, pi
from typing import Iterable

from .model import Board, Bounds, Layer, Point, arc_points
from .macro_export import is_macro

Box = tuple[float, float, float, float]
Segment = tuple[Point, Point, str]
EPS = 1e-7
MAX_BUILD_OBJECTS = 2_000_000
DEFAULT_RAIL_WIDTH = 8.0
DEFAULT_FIDUCIAL_DIAMETER = 1.0
DEFAULT_FIDUCIAL_MASK_DIAMETER = 3.0
MODES = {
    "route": ("route", "route"), "vcut": ("vcut", "vcut"),
    "none": ("none", "none"), "x_vcut": ("vcut", "route"),
    "y_vcut": ("route", "vcut"),
}


@dataclass(slots=True)
class PanelParams:
    cols: int = 2
    rows: int = 2
    gap_x: float = 2.0
    gap_y: float = 2.0
    rail_top: bool = True
    rail_bottom: bool = True
    rail_left: bool = False
    rail_right: bool = False
    rail_width: float = DEFAULT_RAIL_WIDTH
    separation: str = "route"
    router_bit_diameter: float = 1.6
    mouse_bite: bool = True
    mouse_bite_diameter: float = 0.55
    mouse_bite_spacing: float = 0.85  # centre to centre
    mouse_bite_count: int = 8
    tooling_hole_diameter: float = 2.0  # zero disables
    fiducial_diameter: float = DEFAULT_FIDUCIAL_DIAMETER  # zero disables
    fiducial_mask_opening: float = DEFAULT_FIDUCIAL_MASK_DIAMETER - DEFAULT_FIDUCIAL_DIAMETER
    alternate: str = "none"
    origin_x: float = 10.0
    origin_y: float = 10.0
    groups: int = 1
    tab_shift: float = 0.0
    solid_tab_width: float = 0.0
    first_alternate: bool = False
    unit_width: float | None = None
    unit_height: float | None = None


@dataclass(frozen=True, slots=True)
class Profile:
    bounds: Bounds
    source: str
    contours: tuple[tuple[Point, ...], ...] = ()
    warning: str = ""
    rectangular: bool = False
    export_block_reason: str = "未核验单板外框，不生成刀路或导出"
    array_evidence: str = ""  # if not empty, only the explicit artwork-array mode may export
    arc_margin: float = 0.0  # maximum difference between arc and preview chord


@dataclass(slots=True)
class PanelPlan:
    unit: Box
    cells: list[tuple[float, float, bool]]
    array: Box
    panel: Box
    rails: list[Box]
    cuts: list[Segment]
    cut_width: float
    bites: list[Point]
    bite_diameter: float
    tooling: list[Point]
    tooling_diameter: float
    fiducials: list[Point]
    fiducial_diameter: float
    tabs: list[Box]
    pitch: tuple[float, float]
    profile: Profile
    warnings: list[str]
    alternate: str
    utilisation: float
    object_estimate: int
    export_block_reason: str = ""
    array_reference_only: bool = False
    fiducial_mask_diameter: float = 0.0


def _near(a: Point, b: Point, tolerance: float = EPS) -> bool:
    return abs(a.x-b.x) <= tolerance and abs(a.y-b.y) <= tolerance


def _vertices(points: Iterable[Point]) -> tuple[Point, ...]:
    ps: list[Point] = []
    for p in points:
        if not ps or not _near(p, ps[-1]):
            ps.append(p)
    if len(ps) > 1 and _near(ps[0], ps[-1]):
        ps.pop()
    return tuple(ps)


def _segments(points: tuple[Point, ...]):
    return zip(points, points[1:] + points[:1])


def _signed_area(points: tuple[Point, ...]) -> float:
    # Translate before the shoelace sum to avoid cancellation at large offsets.
    x, y = points[0].x, points[0].y
    return sum((a.x-x)*(b.y-y) - (a.y-y)*(b.x-x) for a, b in _segments(points)) / 2


def _axis_rect(outline: tuple[Point, ...], bounds: Bounds) -> bool:
    """Every edge lies on the same rectangle, not just a close area match."""
    if abs(abs(_signed_area(outline)) - bounds.width*bounds.height) > EPS:
        return False
    return all(
        (abs(a.x-b.x) < EPS and min(abs(a.x-bounds.left), abs(a.x-bounds.right)) < EPS)
        or (abs(a.y-b.y) < EPS and min(abs(a.y-bounds.bottom), abs(a.y-bounds.top)) < EPS)
        for a,b in _segments(outline)
    )


def _source_edges(layer: Layer) -> set:
    """Positive original centerline segments, with the shared arc discretization."""
    def key(a, b):
        return frozenset((a, b))
    edges = set()
    for draw in layer.draws:
        if draw.polarity != "D":
            continue
        if draw.arc and draw.center:
            ps = arc_points(draw.start, draw.end, draw.center, draw.clockwise)
            ps[0], ps[-1] = draw.start, draw.end
            edges.update(key(a,b) for a,b in zip(ps,ps[1:]))
        else:
            edges.add(key(draw.start, draw.end))
    for region in layer.regions:
        if region.polarity == "D":
            edges.update(key(a,b) for contour in region.contours
                         for a,b in _segments(_vertices(contour)))
    return edges


def _artwork_bounds(board: Board) -> Bounds | None:
    bound = None
    for layer in board.layers:
        if layer.bounds:
            bound = layer.bounds if bound is None else bound.union(layer.bounds)
    return bound


def _art_support(board: Board, bounds: Bounds, exterior) -> tuple[int, bool, bool]:
    """Bounded independent copper/drill check, never derive edges from artwork.

    Require non-collinear support in more than one fabrication file to accept
    a single-layer geometry repair for artwork-only array placement.
    """
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainterPathStroker
    stroke = QPainterPathStroker()
    stroke.setWidth(.12)
    envelope = exterior.united(stroke.createStroke(exterior))
    enough = 0
    conflict = False
    copper = False
    for layer in board.layers:
        is_copper = layer.kind in {"顶层线路", "底层线路", "内层线路", "顶层焊盘", "底层焊盘"}
        if layer.negative or not (is_copper or layer.kind == "钻孔"):
            continue
        points = {f.center for f in layer.flashes[::max(1, ceil(len(layer.flashes)/200))]
                  if f.polarity == "D"}
        for d in layer.draws[::max(1, ceil(len(layer.draws)/100))]:
            if d.polarity == "D":
                points.update((d.start,d.end))
        n = len(points)
        if not n:
            continue
        hits = [p for p in points if envelope.contains(QPointF(p.x,p.y))]
        if n-len(hits) > max(1, .025*n):
            conflict = True
        span = Bounds.from_points(hits)
        if len(hits) >= 6 and span and (
                span.width >= .35*bounds.width and span.height >= .35*bounds.height):
            enough += 1
            copper = copper or is_copper
    return enough, copper, conflict


def _corroborate_repair(board: Board, layer: Layer, exterior, bounds: Bounds) -> str:
    from . import simulate as sim
    from PySide6.QtGui import QPainterPathStroker

    support, copper, conflict = _art_support(board, bounds, exterior)
    if conflict:
        return ""
    tolerance = .065
    stroke = QPainterPathStroker()
    stroke.setWidth(tolerance * 2)
    for other in board.layers:
        if (other is layer or other.kind != "板框" or other.negative
                or other.draws is layer.draws or not other.draws
                or any(d.polarity != "D" for d in other.draws)):
            continue
        loops = sim.closed_loop_points(other)
        if not loops or other.sim_cache.support:
            continue
        candidate = max(loops, key=sim._area)
        b = Bounds.from_points(candidate)
        if max(abs(b.left-bounds.left), abs(b.bottom-bounds.bottom),
               abs(b.right-bounds.right), abs(b.top-bounds.top)) > tolerance:
            continue
        shape = sim._polygon_path(candidate)
        if any(p is not candidate and not shape.contains(sim._polygon_path(p)) for p in loops):
            continue
        if (shape.subtracted(exterior.united(stroke.createStroke(exterior))).isEmpty()
                and exterior.subtracted(shape.united(stroke.createStroke(shape))).isEmpty()):
            return "修复外轮廓经两份机械图交叉核对；仅按此轮廓排布，原板边仍是复核参考"
    if support >= 2 and copper:
        return "修复外轮廓与多层铜形或钻孔位置相符；仅按此轮廓排布，原板边仍是复核参考"
    return ""


def _nested_populated_cells(board: Board, inner, outer_area: float) -> bool:
    """Multiple repeated closed, *populated* interiors can be whole subboards."""
    from . import simulate as sim
    from PySide6.QtCore import QPointF

    items = [(loop, Bounds.from_points(loop), abs(_signed_area(loop))) for loop in inner]
    items = [entry for entry in items if max(12., .035*outer_area) <= entry[2] <= .5*outer_area]
    if not 2 <= len(items) <= 96:
        return False
    points = set()
    for l in board.layers:
        if l.negative or l.kind not in {"顶层线路", "底层线路", "内层线路", "钻孔"}:
            continue
        points.update(f.center for f in l.flashes[::max(1, ceil(len(l.flashes)/600))] if f.polarity=="D")
    if len(points) < 8:
        return False
    found = []
    for contour, bb, area in items:
        if not any(abs(bb.width-b.width)<.06 and abs(bb.height-b.height)<.06
                   and abs(area-a)<.01*area and other is not contour for other,b,a in items):
            continue
        path = sim._polygon_path(contour)
        interior = Bounds.from_points(
            p for p in points if bb.left+.03 < p.x < bb.right-.03 and
            bb.bottom+.03 < p.y < bb.top-.03 and path.contains(QPointF(p.x,p.y)))
        if interior is not None and interior.width > .28*bb.width and interior.height > .28*bb.height:
            if any(abs(bb.width-b.width)<.06 and abs(bb.height-b.height)<.06
                   and abs(area-a)<.01*area for b,a in found):
                return True
            found.append((bb,area))
    return False


def measure_profile(board: Board) -> Profile:
    """Use the simulation's mechanical contours, then independently qualify CAM."""
    from . import simulate as sim

    def fallback(reason: str) -> Profile:
        bounds = _artwork_bounds(board)
        if bounds is None or min(bounds.width, bounds.height) <= EPS:
            raise ValueError("没有可用的单板外形")
        return Profile(bounds, "图元范围（仅示意）", (), reason, export_block_reason=reason)

    layer = sim.outline_layer(board)
    if layer is None:
        return fallback("未识别闭合的单板轮廓，图元范围只用于排布预览，不生成刀路或导出")
    source_loops = sim.closed_loop_points(layer)
    raw = sorted((_vertices(loop) for loop in source_loops if len(loop) >= 3),
                 key=lambda ps: abs(_signed_area(ps)) if len(ps) >= 3 else 0, reverse=True)
    raw = [ps for ps in raw if len(ps) >= 3 and abs(_signed_area(ps)) > EPS]
    if not raw:
        return fallback("板框没有有效的闭合面积，无法验证单板尺寸")
    # Avoid repeated expensive boolean tests on artwork mistaken for a profile.
    if len(raw) > 512 or sum(map(len, raw)) > 300_000:
        return fallback("轮廓太复杂，无法确认单板与内槽的关系，不导出")
    outer = raw[0]
    bounds = Bounds.from_points(outer)
    if bounds is None or min(bounds.width, bounds.height) <= EPS:
        return fallback("已识别轮廓没有有效的单板尺寸")
    shape = sim._polygon_path(outer)
    outside, inner = [], []
    for loop in raw[1:]:
        (inner if shape.contains(sim._polygon_path(loop)) else outside).append(loop)

    panel = (
        sim._named(layer, "panel_outline")
        or any(sim._named(l, name) for l in board.layers
               for name in ("panel_vcut", "panel_route", "panel_rails"))
        or bool(outside or layer.sim_cache.support or sim._external_rails(board, layer))
        or _nested_populated_cells(board, inner, abs(_signed_area(outer)))
        or bool(sim._artwork_units(board, layer, source_loops)
                or sim._edge_rail_profiles(board, layer, source_loops)
                or sim._separate_panel_material(board, layer, source_loops))
    )
    if panel:
        bounds = sim.material_bounds(board, use_reported=False) or bounds
        reason = "检测到多个板体、工艺边或已拼版轮廓，请选原始单板；当前只提供排布预览"
        return Profile(bounds, "拼板或多轮廓原稿（仅示意）", tuple(raw), reason,
                       export_block_reason=reason)

    # A large unresolved perimeter can surround several valid holes. In that
    # case the biggest closed path must not masquerade as the unit outline.
    scan = Bounds.from_points(p for d in layer.draws for p in (d.start,d.end))
    if scan and (bounds.width < .65*scan.width or bounds.height < .65*scan.height):
        missing = sum(not (bounds.left-.04 <= p.x <= bounds.right+.04 and
                           bounds.bottom-.04 <= p.y <= bounds.top+.04)
                      for p in {p for d in layer.draws for p in (d.start,d.end)})
        if missing >= 3:
            return fallback("闭合轮廓只覆盖部分机械外形，可能是板内孔槽，不能作为排板尺寸")

    reason = ""
    rect = _axis_rect(outer, bounds)
    repair = layer.sim_cache.repair
    evidence = ""
    positive = not layer.negative and not any(d.polarity != "D" for d in layer.draws)
    if layer.kind != "板框" or not positive or any(r.polarity != "D" for r in layer.regions):
        reason = "没有确认独立的正片单板外框，机械刀路不能当作成品板边"
    elif repair:
        reason = "板框由断点或重叠线修复，未验证沿边刀路；请提供源 CAD 闭合完工板框后再生成分板方案"
        if not sim._profile_warning(board, layer):
            evidence = _corroborate_repair(board, layer, shape, bounds)
    elif (warning := sim._profile_warning(board, layer)):
        reason = warning
    if not reason:
        edges = _source_edges(layer)
        if not all(frozenset(edge) in edges for loop in (outer, *inner)
                   for edge in _segments(loop)):
            reason = "板框或孔槽不是原始图形中精确连接的闭环，不能生成可导出的刀路"
    # Preview arcs are tessellated at at most 2 degrees. Guard against a
    # shallow unrepresented protrusion when two true arcs nearly touch.
    arc_margin = 0.0
    for d in layer.draws:
        if not d.arc or d.center is None:
            continue
        r0 = hypot(d.start.x-d.center.x, d.start.y-d.center.y)
        r1 = hypot(d.end.x-d.center.x, d.end.y-d.center.y)
        arc_margin = max(arc_margin, max(r0,r1)*(1-cos(pi/180)) + abs(r0-r1))
    source = ("修复轮廓中心线（仅示意）" if repair else "板框中心线")
    return Profile(bounds, source, (outer, *inner), reason,
                   rectangular=rect, export_block_reason=reason, array_evidence=evidence,
                   arc_margin=arc_margin)


def _validate_numbers(p: PanelParams):
    if not all(isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 50
               for n in (p.cols, p.rows)):
        raise ValueError("行、列数量须在 1 到 50 之间")
    if p.separation not in MODES or p.alternate not in {
            "none", "column", "row", "flip_x", "flip_y", "turn_x", "turn_y"}:
        raise ValueError("未知分板或交替方式")
    for attr in p.__slots__:
        x = getattr(p, attr)
        if isinstance(x, (int, float)) and not isfinite(x):
            raise ValueError("拼板数值须为有限数")
    if min(p.gap_x, p.gap_y, p.tooling_hole_diameter, p.fiducial_diameter,
           p.fiducial_mask_opening, p.solid_tab_width) < 0:
        raise ValueError("板间隙、直径、开窗扩展及桥宽不能为负值")
    if any((p.rail_left, p.rail_right, p.rail_top, p.rail_bottom)) and p.rail_width < 3:
        raise ValueError("启用工艺边时边宽至少为 3 mm")


def _unit(profile: Profile, p: PanelParams) -> Bounds:
    b = profile.bounds
    w = p.unit_width if p.unit_width is not None else b.width
    h = p.unit_height if p.unit_height is not None else b.height
    if min(w, h) <= EPS:
        raise ValueError("单只尺寸需要大于 0")
    if w + EPS < b.width or h + EPS < b.height:
        raise ValueError("校正尺寸不能小于已识别的闭合板框，否则单元会越界")
    w, h = max(w,b.width), max(h,b.height)
    cx, cy = (b.left + b.right) / 2, (b.bottom + b.top) / 2
    return Bounds(cx-w/2, cy-h/2, cx+w/2, cy+h/2)


def _rail_features(p: PanelParams, vertical: bool, lo: float, hi: float, line: float,
                   cross_scores: list[float], tooling: list[Point], marks: list[Point],
                   add_third: bool, reverse: bool):
    """Fit through-holes and un-drilled copper marks inside a rail, away from scores."""
    used = [(x, 0.0) for x in cross_scores]
    length = hi - lo
    for label, diameter, dest, fractions in (
        ("定位孔", p.tooling_hole_diameter, tooling, (0.1, 0.9)),
        ("Mark 开窗", p.fiducial_diameter + p.fiducial_mask_opening
         if p.fiducial_diameter > 0 else 0, marks,
         (0.29, 0.71) if add_third else ((0.66,) if reverse else (0.34,))),
    ):
        if not diameter:
            continue
        radius = diameter / 2
        margin = radius + 0.3
        if 2 * margin > p.rail_width + EPS:
            raise ValueError(f"{label}距离边缘不足 0.3 mm，请加宽工艺边或减小直径")
        for frac in fractions:
            limits = [(lo + margin, hi - margin)]
            for pos, other in used:
                clear = radius + other + 0.4
                intervals = []
                for a, b in limits:
                    if a <= min(b, pos - clear):
                        intervals.append((a, min(b, pos - clear)))
                    if max(a, pos + clear) <= b:
                        intervals.append((max(a, pos + clear), b))
                limits = intervals
            desired = lo + length * frac
            candidates = [max(a, min(desired, b)) for a, b in limits if a <= b]
            if not candidates:
                if len(fractions) > 1 and frac == fractions[-1]:
                    break
                raise ValueError(f"工艺边容不下{label}，请减小直径或设为 0 关闭")
            pos = min(candidates, key=lambda q: abs(q - desired))
            used.append((pos, radius))
            dest.append(Point(line, pos) if vertical else Point(pos, line))


def _routed_gap(p: PanelParams, vertical: bool, start: float, gap: float,
                lo: float, hi: float, n: int, span: float, pitch: float,
                cuts: list[Segment], bites: list[Point], tabs: list[Box]):
    """Clear the *whole* gap. Break every sweep for bridges; reserve round tool caps."""
    bit = p.router_bit_diameter
    axis = "X" if vertical else "Y"
    if bit < 0.1 or gap + EPS < bit:
        raise ValueError(f"{axis} 向净间隙须 ≥ 锣刀直径 {bit:.2f} mm，或改为 V 割")
    if gap > 50 or bit > 10:
        raise ValueError("锣槽参数超出范围")
    if not isinstance(p.groups, int) or not 1 <= p.groups <= 10:
        raise ValueError("每边连接桥组数须为 1 至 10")
    d, step, count = p.mouse_bite_diameter, p.mouse_bite_spacing, p.mouse_bite_count
    if p.mouse_bite:
        if not isinstance(count, int) or not 2 <= count <= 40 or d <= 0 or step <= d:
            raise ValueError("邮票孔中心距必须大于孔径，每组 2 至 40 孔")
        if d + 0.1 > gap + EPS:
            raise ValueError(f"{axis} 向间隙不足以布置邮票孔")
    bridge = (count - 1)*step + d + 0.2 if p.mouse_bite else p.solid_tab_width
    intervals = []
    cursor = lo
    if bridge > EPS:
        for row in range(n):
            for group in range(p.groups):
                centre = lo + row*pitch + (group+0.5)*span/p.groups + p.tab_shift
                a, b = centre - bridge/2, centre + bridge/2
                unit_low = lo + row*pitch
                if (a - unit_low < bit + EPS or unit_low + span - b < bit + EPS
                        or a - cursor < bit + EPS):
                    raise ValueError(f"{axis} 向连接桥放不下，请减少孔数、组数、偏移或桥宽")
                intervals.append((cursor, a))
                cursor = b
                tabs.append((start, a, start+gap, b) if vertical else (a, start, b, start+gap))
                if p.mouse_bite:
                    # Dual rows near both break lines if there is material between them.
                    offsets = (d/2, gap-d/2) if gap >= 2*d + 0.1 else (gap/2,)
                    for z in offsets:
                        for i in range(count):
                            along = centre + (i-(count-1)/2)*step
                            bites.append(Point(start+z, along) if vertical else Point(along, start+z))
    intervals.append((cursor, hi))
    # A single pass for equal bit/gap. Wider channels need overlapping parallel passes.
    steps = max(0, ceil((gap-bit-EPS)/(0.8*bit)))
    if len(cuts) + len(intervals)*(steps + 1) > 100_000:
        raise ValueError("锣槽刀路过多，请减小间隙或阵列数量")
    for j in range(steps + 1):
        at = start + bit/2 + (gap-bit)*j/max(1, steps)
        for a, b in intervals:
            a, b = a + bit/2, b - bit/2
            if b - a <= EPS:
                raise ValueError("锣槽没有足够的起落刀空间，请调整刀径或连接桥")
            v0, v1 = (Point(at, a), Point(at, b)) if vertical else (Point(a, at), Point(b, at))
            cuts.append((v0, v1, "route"))


def _check_connectivity(params: PanelParams, modes: tuple[str, str],
                        tabs: list[Box]) -> bool:
    """Check intact links after through routing, treating score lines as solid."""
    cols, rows = params.cols, params.rows
    if cols*rows <= 1 or params.separation == "none":
        return True
    peers = list(range(cols*rows))
    def root(i):
        while peers[i] != i:
            peers[i] = peers[peers[i]]
            i = peers[i]
        return i
    def join(i, j):
        peers[root(i)] = root(j)

    # _routed_gap constructs the requested bridges on every seam, aligned
    # with both full physical edges of a verified rectangle.
    for row in range(rows):
        for col in range(cols):
            i = row*cols + col
            if col and (modes[0] != "route" or tabs):
                join(i, i-1)
            if row and (modes[1] != "route" or tabs):
                join(i, i-cols)
    # Side rails are never milled through in the rectangular planner.
    for col, enabled in ((0, params.rail_left), (cols-1, params.rail_right)):
        if enabled:
            for row in range(1, rows):
                join(col, row*cols+col)
    for row, enabled in ((0, params.rail_bottom), (rows-1, params.rail_top)):
        if enabled:
            for col in range(1, cols):
                join(row*cols, row*cols+col)
    return all(root(i) == root(0) for i in range(cols*rows))


def plan_panel(board: Board, params: PanelParams, profile: Profile | None = None) -> PanelPlan:
    p = params
    _validate_numbers(p)
    profile = profile or measure_profile(board)
    unit = _unit(profile, p)
    w, h = unit.width, unit.height
    mx, my = MODES[p.separation]
    gx = 0 if mx == "vcut" else p.gap_x
    gy = 0 if my == "vcut" else p.gap_y
    px, py = w + gx, h + gy
    l, b = p.origin_x, p.origin_y
    r, t = l + w + (p.cols-1)*px, b + h + (p.rows-1)*py
    array_only = p.separation == "none"
    rail_reference = not (array_only and profile.array_evidence)
    rw = p.rail_width
    ll, bb = l - rw*(p.rail_left and rail_reference), b - rw*(p.rail_bottom and rail_reference)
    rr, tt = r + rw*(p.rail_right and rail_reference), t + rw*(p.rail_top and rail_reference)
    if max(map(abs, (ll, bb, rr, tt))) >= 9999.9999995:
        raise ValueError("拼板坐标超出 Gerber 4.6 范围，请缩小阵列")
    warnings = [profile.warning] if profile.warning else []
    blocked = profile.export_block_reason
    if array_only and profile.array_evidence:
        blocked = ""
        warnings = [profile.array_evidence]
    if array_only and not blocked:
        margin = .15 if profile.array_evidence else 0.
        if not profile.rectangular and profile.arc_margin:
            margin += 2*profile.arc_margin + 2.e-6
        # Upward round for inputs displayed in .01 mm.
        margin = ceil(margin*100 - EPS)/100
        if ((p.cols > 1 and gx+w-profile.bounds.width < margin-EPS) or
                (p.rows > 1 and gy+h-profile.bounds.height < margin-EPS)):
            blocked = f"外框含修复点或圆弧，X/Y 相邻单元的排布间距请至少留 {margin:.2f} mm"
    if not blocked and p.alternate != "none" and any(
        is_macro(f.aperture) for layer in board.layers for f in layer.flashes
    ):
        blocked = "自定义多边形光圈暂仅支持同方向阵列；请关闭交替旋转或镜像后导出"
    resized = (abs(w-profile.bounds.width)>EPS or abs(h-profile.bounds.height)>EPS)
    if not blocked and p.separation != "none":
        if resized:
            blocked = "手动校正只改变排布范围，连接桥与 V 割不会随板框伸长；恢复实际板框尺寸再导出"
        elif not profile.rectangular:
            blocked = ("异形单板按真实轮廓排布；尚未验证沿边刀路及连接桥，不生成矩形替代刀路。"
                       "可显式选“不分板”进行图层阵列复核")
    plan_cuts = not blocked and p.separation != "none"
    if p.unit_width is not None or p.unit_height is not None:
        warnings.append("手动校正只改排布尺寸，不拉伸原图元")
    count = p.cols*p.rows
    if count*p.groups*max(1, p.mouse_bite_count) > 150_000 and p.mouse_bite:
        raise ValueError("邮票孔过多，请减小组数或阵列数量")
    cells = []
    for row in range(p.rows):
        for col in range(p.cols):
            idx = col if p.alternate in ("column", "flip_x", "turn_x") else row
            alt = p.alternate != "none" and (bool(idx % 2) != p.first_alternate)
            cells.append((l + col*px - unit.left, b + row*py - unit.bottom, alt))

    cuts, tabs, bites, tooling, marks, rails = [], [], [], [], [], []
    sx, sy = [], []
    if plan_cuts:
        # Flush process edges are separated by scores, not a slot through the board.
        sx = ([l] if p.rail_left else []) + ([r] if p.rail_right else [])
        sy = ([b] if p.rail_bottom else []) + ([t] if p.rail_top else [])
    for col in range(1, p.cols if plan_cuts else 1):
        x = l + col*px - gx
        if mx == "vcut":
            sx.append(x)
        elif mx == "route":
            _routed_gap(p, True, x, gx, b, t, p.rows, h, py, cuts, bites, tabs)
    for row in range(1, p.rows if plan_cuts else 1):
        y = b + row*py - gy
        if my == "vcut":
            sy.append(y)
        elif my == "route":
            _routed_gap(p, False, y, gy, l, r, p.cols, w, px, cuts, bites, tabs)
    cuts.extend((Point(x, bb), Point(x, tt), "vcut") for x in sx)
    cuts.extend((Point(ll, y), Point(rr, y), "vcut") for y in sy)
    edges = [(p.rail_bottom, False, (ll, bb, rr, b), b-rw/2),
             (p.rail_top, False, (ll, t, rr, tt), t+rw/2),
             (p.rail_left, True, (ll, b, l, t), l-rw/2),
             (p.rail_right, True, (r, b, rr, t), r+rw/2)]
    nr = sum(1 for enabled, *_ in edges if enabled)
    for enabled, vertical, rect, line in edges:
        if not enabled or not rail_reference:
            continue
        if plan_cuts:
            _rail_features(p, vertical, b if vertical else l, t if vertical else r, line,
                           sy if vertical else sx, tooling, marks, nr == 2 and not rails,
                           bool(len(rails) % 2))
        rails.append(rect)
    if p.separation == "none":
        warnings.append("仅图层阵列：不生成分板刀路、连接桥、定位孔或 Mark，不是可分板的 CAM 方案")
    elif plan_cuts and not _check_connectivity(p, (mx,my), tabs):
        blocked = "锣槽切开后有单元未连接，请加连接桥或工艺边；当前仅供预览"
    if blocked and blocked not in warnings:
        warnings.append(blocked)
    if any(kind == "route" for _, _, kind in cuts) and not tabs:
        warnings.append("锣槽无连接桥，可能产生散板")
    if p.alternate in {"flip_x", "flip_y", "column", "row"} and any(
            layer.kind == "内层线路" for layer in board.layers):
        warnings.append("内层叠序须人工复核；换面仅支持双面板导出")
    if any(layer.warnings for layer in board.layers):
        warnings.append("原工程有解析警告，请先核对图层")
    for layer in board.layers:
        if layer.kind == "钻孔" and any(
                not (unit.left-EPS <= f.center.x <= unit.right+EPS and
                     unit.bottom-EPS <= f.center.y <= unit.top+EPS) for f in layer.flashes):
            warnings.append("原钻孔中心超出板框，请核对钻孔单位与原点")
            break
    estimate = board.object_count*count + len(cuts)+len(bites)+len(tooling)+2*len(marks)
    if estimate > MAX_BUILD_OBJECTS:
        warnings.append("图元超出完整构建上限，请减小拼板数量")
    return PanelPlan((unit.left,unit.bottom,unit.right,unit.top), cells, (l,b,r,t),
                     (ll,bb,rr,tt), rails, cuts, p.router_bit_diameter, bites,
                     p.mouse_bite_diameter, tooling, p.tooling_hole_diameter, marks,
                     p.fiducial_diameter, tabs, (px,py), profile, warnings, p.alternate,
                     count*w*h/((rr-ll)*(tt-bb)), estimate, blocked, array_only,
                     fiducial_mask_diameter=(p.fiducial_diameter + p.fiducial_mask_opening
                                             if marks else 0.0))
