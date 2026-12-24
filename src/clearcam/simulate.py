"""PCB material preview and PNG output. All geometry is in board mm.

Use the real profile, including curves, islands and nested cut-outs. A raster
estimate is a last resort for a panel with no closed internal geometry;
it never modifies the board or enters a fabrication export.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from math import ceil, floor, isfinite, sqrt
from pathlib import Path

from PySide6.QtCore import QIODevice, QPointF, QRectF, QSaveFile, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPolygonF, QTransform

from .model import Board, Bounds, Draw, Layer, Point, arc_points
from .render import LayerRenderer

SIM_BACKGROUND = "#000000"
SIM_MASK = "#03660B"
SIM_COPPER = "#1D7E18"
SIM_GOLD = "#DABF01"
SIM_SUBSTRATE = "#9C753B"   # exposed laminate, not a gold pad
SIM_SILK = "#FFFFFF"

# (label, mask, copper under mask, silk). Display presets, not fabrication data.
MASK_PRESETS = {
    "green": ("绿色", SIM_MASK, SIM_COPPER, SIM_SILK),
    "red": ("红色", "#921B23", "#B1343B", SIM_SILK),
    "blue": ("蓝色", "#154484", "#2663A9", SIM_SILK),
    "black": ("黑色", "#202229", "#363943", SIM_SILK),
    "white": ("白色", "#EFEFE9", "#C9CCC3", "#273038"),
    "yellow": ("黄色", "#CE9D14", "#AB790F", "#273038"),
    "purple": ("紫色", "#533281", "#7448A4", SIM_SILK),
}
FINISH_PRESETS = {
    "enig": ("沉金（ENIG）", SIM_GOLD),
    "hasl": ("喷锡（HASL）", "#BFC7D0"),
    "osp": ("有机保焊膜（OSP）", "#BD784E"),
    "silver": ("沉银（ImAg）", "#DCE1E5"),
    "tin": ("沉锡（ImSn）", "#A8B4BC"),
}

SIM_HOLE = "#000000"
SIM_BLIND_RECESS = "#14232A"
SIM_SCORE = "#BED499"       # scored, not milled through
SIMPLE_BACKGROUND = "#000000"
SIMPLE_BOARD = "#22B14C"
SIMPLE_RAIL = "#2C5BCC"
SIMPLE_SILK = "#FFFFFF"
SIMPLE_HOLE = "#000000"
RAIL_NAME_SUFFIX = "_rails"
PANEL_OUTLINE_NAME = "panel_outline"
TOP_COPPER, BOTTOM_COPPER = "顶层线路", "底层线路"
TOP_MASK, BOTTOM_MASK = "顶层阻焊", "底层阻焊"
TOP_SILK, BOTTOM_SILK = "顶层丝印", "底层丝印"
DRILL = "钻孔"
OUTLINE_KINDS = {"板框", "其他"}
FAB_KINDS = ("顶层线路", "底层线路", "内层线路", "顶层阻焊", "底层阻焊",
             "顶层丝印", "底层丝印", "顶层焊盘", "底层焊盘",
             "顶层钢网", "底层钢网", "钻孔")
MATERIAL_PX_PER_MM = 4.0
MATERIAL_GROW_MM = 1.2
MATERIAL_MIN_SHARE = 0.6
_FMT = QImage.Format.Format_ARGB32_Premultiplied
_MODE = QPainter.CompositionMode


def _named(layer: Layer, name: str) -> bool:
    stem = Path(layer.name).stem.lower()
    return stem == name or stem.endswith("_" + name)


def _area(points):
    return abs(sum(a.x*b.y - b.x*a.y
                   for a, b in zip(points, points[1:] + points[:1]))) * 0.5


def _chain_loops(segments):
    """Prune open leader lines before chaining; adjacent arcs may be reversed."""
    edges, adjacency = [], {}
    for index, (a, b) in enumerate(segments):
        ka, kb = (round(a.x, 3), round(a.y, 3)), (round(b.x, 3), round(b.y, 3))
        edges.append((ka, kb))
        if ka != kb:
            for point in (ka, kb):
                adjacency.setdefault(point, {}).update({index: None})
    leaves = deque(p for p, incident in adjacency.items() if len(incident) == 1)

    def pop_edge(index):
        for p in edges[index]:
            adjacency[p].pop(index, None)

    while leaves:
        p = leaves.popleft()
        if len(adjacency[p]) != 1:
            continue
        i = next(iter(adjacency[p]))
        pop_edge(i)
        for point in edges[i]:
            if len(adjacency[point]) == 1:
                leaves.append(point)
    loops, ids = [], []
    for i, (start, cursor) in enumerate(edges):
        if i not in adjacency.get(start, ()):
            continue
        pop_edge(i)
        loop, indices = list(segments[i]), [i]
        while cursor != start and adjacency[cursor]:
            nxt = next(iter(adjacency[cursor]))
            pop_edge(nxt)
            far = int(edges[nxt][0] == cursor)
            cursor = edges[nxt][far]
            loop.append(segments[nxt][far])
            indices.append(nxt)
        if cursor == start and len(indices) >= 3 and _area(loop) > 1.e-9:
            loops.append(loop)
            ids.append(indices)
    return loops, ids


def _recover_dominant_outline(layer, exact):
    # Only dedicated board profiles: never weld miscellaneous mechanical ink
    # or router tool paths into a board. Keep the tolerance sub-plot width.
    if (layer.kind != "板框" or layer.regions or not 3 <= len(layer.draws) <= 2500
            or layer.negative or any(d.polarity != "D" for d in layer.draws)
            or not (layer.file_function[:1] == ("profile",)
                    or Path(layer.name).suffix.lower() == ".gko"
                    or any(k in layer.name.lower() for k in ("edge_cuts", "edge.cuts", "profile")))):
        return exact
    span = Bounds.from_points(p for d in layer.draws for p in (d.start, d.end))
    if min(span.width, span.height) < 1:
        return exact
    largest = max(map(_area, exact), default=0)
    if largest >= .30 * span.width * span.height:
        return exact
    stitched = _stitch_mechanical_outlines(layer, .002)
    if not stitched:
        return exact
    outer = max(stitched, key=_area)
    box = Bounds.from_points(outer)
    if (box.width < .95*span.width or box.height < .95*span.height
            or _area(outer) < max(3*largest, .30*span.width*span.height)):
        return exact
    shape = _polygon_path(outer)
    # Overlapping alternative edge strokes are not independent voids.
    return [outer] + [q for q in stitched if q is not outer and shape.contains(_polygon_path(q))]


@dataclass(slots=True)
class _ProfileCache:
    stamp: tuple
    loops: list
    repair: str = ""
    rail_key: tuple | None = None
    rails: tuple = ()
    review: tuple | None = None
    support: tuple | None = None
    rail_cuts: tuple | None = None


def _overrun_endpoints(draws):
    """Trim *overlapping* line tips, never extend a line across a real gap.

    Some exports run the end of a straight stroke beyond the start of the
    next line/arc. The two endpoints can be much farther apart than any safe
    snap tolerance. Only trim to a point already on the line, near its end;
    leave branches, interior crossings and ambiguous contacts alone.
    """
    grid = defaultdict(set)
    incident = defaultdict(set)
    for d in draws:
        if d.start == d.end:
            continue
        for p, other in ((d.start, d.end), (d.end, d.start)):
            grid[floor(p.x), floor(p.y)].add(p)
            incident[p].add((other, d.center))

    trims = {}
    for d in draws:
        if d.arc:
            continue
        for p, other in ((d.start, d.end), (d.end, d.start)):
            if len(incident[p]) != 1:
                continue
            vx, vy = other.x-p.x, other.y-p.y
            length = sqrt(vx*vx+vy*vy)
            limit = min(.6, 2*d.aperture.size_x, .2*length)
            if limit <= .002:
                continue
            x, y = floor(p.x), floor(p.y)
            contacts = set()
            for i in range(x-1, x+2):
                for j in range(y-1, y+2):
                    for q in grid.get((i,j), ()):
                        dx, dy = q.x-p.x, q.y-p.y
                        if (.002*length < vx*dx+vy*dy <= limit*length
                                and abs(vx*dy-vy*dx) <= .002*length
                                and len(incident[q]) == 1):
                            contacts.add(q)
            if len(contacts) == 1:
                trims[p] = next(iter(contacts))
    # Two collinear strokes may overlap in both directions. Keep one end
    # deterministically instead of exchanging their endpoints.
    return {p: q for p, q in trims.items() if q not in trims or
            (trims[q] == p and (p.x,p.y) > (q.x,q.y))}


def _repair_fragmented_profile(layer, exact):
    """Recover a missing dominant perimeter or a repeated group, not a bbox.

    Only dedicated positive profiles participate. Leave a complete outer
    boundary alone, especially when it encloses genuinely empty pockets.
    A .rout, panel cut path or score must never be joined with this policy.
    """
    if (layer.kind != "板框" or layer.regions or layer.negative
            or not 3 <= len(layer.draws) <= 2500 or len(exact) > 300
            or _named(layer, PANEL_OUTLINE_NAME)
            or any(d.polarity != "D" for d in layer.draws)
            or not (layer.file_function[:1] == ("profile",)
                    or Path(layer.name).suffix.lower() in (".gko", ".gm1")
                    or any(k in layer.name.lower() for k in ("edge_cuts", "edge.cuts", "profile")))):
        return exact, ""
    span = Bounds.from_points(p for d in layer.draws for p in (d.start, d.end))
    if min(span.width, span.height) < 1:
        return exact, ""
    total = span.width*span.height

    def covers(box):
        return box.width >= .95*span.width and box.height >= .95*span.height

    old = [(p, Bounds.from_points(p), _area(p)) for p in exact]
    full = [(p,b,a) for p,b,a in old if a >= .30*total and covers(b)]
    if full:
        # A walk through shared corners of duplicated rail strokes can
        # masquerade as a complete frame. Require actual duplicate edges.
        edges = [(frozenset((d.start,d.end)),d.center) for d in layer.draws]
        if len(edges)-len(set(edges)) < 4:
            return exact, ""
    stitched = _stitch_mechanical_outlines(layer, .032, trim_overruns=True)
    if not stitched or len(stitched) > 300:
        return exact, ""
    items = [(p, Bounds.from_points(p), _area(p)) for p in stitched]
    outer, box, area = max(items, key=lambda it: it[2])
    if full:
        if any(a >= .30*total and covers(b) for _,b,a in items):
            return exact, ""
        old = [it for it in old if it not in full]
    largest = max((a for _, _, a in old), default=0.)
    if covers(box) and area >= max(.30*total, 3*largest):
        # The old loops are *inside* the new boundary (slots, tooling, etc.).
        # A large annotation rectangle must not swallow a separate board.
        shape = _polygon_path(outer)
        if all(shape.contains(_polygon_path(p)) for p in exact):
            return [outer, *exact], "按轮廓线端点重建外框，保留原有闭合孔槽，仅供仿真"
        return exact, ""

    def peers(b, a, c, m):
        return (abs(b.width-c.width) < .055 and abs(b.height-c.height) < .055
                and abs(a-m) <= .006*max(a,m))

    def same(b, a, c, m):
        return peers(b,a,c,m) and abs(b.left-c.left) < .04 and abs(b.bottom-c.bottom) < .04

    # Look for repeated *disjoint* silhouettes, including long narrow rails.
    # Never fill the space between them. A small standalone tooling loop is
    # not enough evidence to invent an edge or cast an entire board.
    bodies = [(p,b,a) for p,b,a in items if a >= max(4., .001*total)
              and min(b.width,b.height) >= 1 and a >= .25*b.width*b.height]
    repeated = [(p,b,a) for p,b,a in bodies if any(
        peers(b,a,c,m) and (abs(b.left-c.left) >= b.width-.04 or
                           abs(b.bottom-c.bottom) >= b.height-.04)
        for _,c,m in bodies)]
    added = [(p,b,a) for p,b,a in repeated if not any(same(b,a,c,m) for _,c,m in old)]
    if not added or sum(a for _,_,a in old + added) < .25*total:
        return exact, ""
    if full and len(added) < 2:
        return exact, ""
    if not covers(Bounds.from_points(p for ps,_,_ in old + added for p in ps)):
        return exact, ""
    for p,b,a in added:
        for q,c,m in old + added:
            if p is q or (min(b.right,c.right)-max(b.left,c.left) <= .04 or
                          min(b.top,c.top)-max(b.bottom,c.bottom) <= .04):
                continue
            # Permit existing small perforations in a recovered cell/edge;
            # reject overlapping bodies and new outlines inside a closed one.
            if m > .2*a or (m > .001*a and not _polygon_path(p).contains(_polygon_path(q))):
                return exact, ""
    # Repeated identical profile strokes otherwise cancel under even-odd
    # fill. Retain all original inner cutouts, once per physical silhouette.
    result = []
    for p,b,a in old + added:
        if not any(same(b,a,c,m) for _,c,m in result):
            result.append((p,b,a))
    return [p for p,_,_ in result], f"按机械线端点和重复轮廓复原 {len(added)} 处板体或工艺边，仅供仿真"


def closed_loop_points(layer: Layer) -> list[list[Point]]:
    """Polyline profiles, including G02/G03 arcs, full circles and G36 regions."""
    stamp = (id(layer.draws), len(layer.draws), id(layer.regions), len(layer.regions),
             layer.name, layer.kind, layer.negative, layer.file_function)
    cached = layer.sim_cache
    if isinstance(cached, _ProfileCache) and cached.stamp == stamp:
        return cached.loops
    segments = []
    for draw in layer.draws:
        if draw.arc and draw.center is not None:
            arc = arc_points(draw.start, draw.end, draw.center, draw.clockwise)
            arc[0], arc[-1] = draw.start, draw.end
            segments.extend(zip(arc, arc[1:]))
        else:
            segments.append((draw.start, draw.end))
    loops, _ = _chain_loops(segments)
    for region in layer.regions:
        for pts in region.contours:
            if len(pts) >= 3 and _area(pts) > 1.e-9:
                loops.append(list(pts))
    recovered = _recover_dominant_outline(layer, loops)
    recovered, note = _repair_fragmented_profile(layer, recovered)
    support = None if note else _peripheral_support(layer, recovered)
    if support:
        plates, bridges, holes = support
        recovered = plates+holes
        note = f"按重叠轮廓复原工艺边、{len(plates)-1} 个子板和 {len(bridges)} 个连接桥，仅供仿真"
    layer.sim_cache = _ProfileCache(stamp, recovered, note, support=support)
    return recovered


def validate_reported_sim_profile(profile: Layer, legacy: Layer) -> bool:
    if (profile.negative or profile.flashes or profile.warnings
            or not 3 <= len(profile.draws) <= 3000
            or not 0 < len(profile.regions) <= 250
            or any(x.polarity != "D" for x in (*profile.draws, *profile.regions))):
        return False
    contours = closed_loop_points(profile)
    if len(contours) < 2:
        return False
    outer = max(contours, key=_area)
    if not _area(outer):
        return False
    legacy_contours = closed_loop_points(legacy)
    if not legacy_contours:
        return False
    first = Bounds.from_points(outer)
    former = Bounds.from_points(max(legacy_contours, key=_area))
    if max(abs(getattr(first, k) - getattr(former, k))
           for k in ("left", "right", "bottom", "top")) > .08:
        return False
    boundary = _polygon_path(outer)
    inside = []
    for contour in contours:
        if contour is outer:
            continue
        cut = _polygon_path(contour)
        if not boundary.contains(cut) or any(cut.intersects(other) for other in inside):
            return False
        inside.append(cut)
    return True


def outline_layer(board: Board) -> Layer | None:
    """Prefer a generated frame, then a closed profile over unrelated artwork."""
    candidates = []
    for layer in board.layers:
        if _named(layer, PANEL_OUTLINE_NAME) and (layer.draws or layer.regions):
            return layer
        if layer.kind not in OUTLINE_KINDS or not (layer.draws or layer.regions):
            continue
        if any(_named(layer, n) for n in ("panel_route", "panel_vcut", "panel_rails")):
            continue
        name = layer.name.lower()
        if layer.kind != "板框" and not any(k in name for k in
                ("profile", "outline", ".rout", ".rou", "edge_cuts", "edge.cuts",
                 "mechanical", "板框", "外形", "锣程")):
            continue
        loops = closed_loop_points(layer)
        if loops:
            area = max(map(_area, loops))
            candidates.append((area, layer.kind == "板框", layer))
    return max(candidates, key=lambda v: v[:2])[2] if candidates else None


def _external_rails(board, layer) -> tuple[Bounds, ...]:
    """Recognise an open rail frame around *closed repeated unit* profiles.

    Some legacy .rout jobs have closed unit loops and slots but outer rails
    drawn as separate straight runs. Require two long, parallel runs outside
    the units AND a physical flash in the strip. Never extend to a stray
    note, a single dimension line, or the overall bounds of all artwork.
    """
    if not layer or _named(layer, PANEL_OUTLINE_NAME):
        return ()
    loops = closed_loop_points(layer)
    if len(loops) < 2:
        return ()
    stamp = tuple((id(l), l.object_count) for l in board.layers)
    cached = layer.sim_cache
    if cached.rail_key == stamp:
        return cached.rails
    boxes = [Bounds.from_points(loop) for loop in loops]
    unit = max(boxes, key=lambda b: b.width*b.height)
    repeat = sum(abs(b.width-unit.width) < .05 and abs(b.height-unit.height) < .05
                 for b in boxes)
    rails = []
    if repeat >= 2:
        frame = Bounds.from_points(p for loop in loops for p in loop)
        marks = [f.center for l in board.layers if _through_drill(l) or l.kind in (TOP_COPPER, BOTTOM_COPPER)
                 for f in l.flashes if f.polarity == "D"]
        edges = {}
        for side, vertical, sign, bound, lo, hi in (
                ("L", True, -1, frame.left, frame.bottom, frame.top),
                ("R", True,  1, frame.right, frame.bottom, frame.top),
                ("B", False, -1, frame.bottom, frame.left, frame.right),
                ("T", False,  1, frame.top, frame.left, frame.right)):
            lines = []
            for draw in layer.draws:
                if draw.arc:
                    continue
                a, b = draw.start, draw.end
                x0, x1, u, v = (a.x, b.x, a.y, b.y) if vertical else (a.y, b.y, a.x, b.x)
                distance = sign*((x0+x1)*.5-bound)
                if distance > .05 and abs(x0-x1) < .05 and abs(v-u) > .1:
                    lines.append((distance, min(u, v), max(u, v)))
            groups = []
            for d, start, end in sorted(lines):
                if not groups or abs(groups[-1][0]-d) > .08:
                    groups.append((d, []))
                groups[-1][1].append((start, end))
            supported = []
            for d, spans in groups:
                covered, pos = 0., lo
                for a, b in sorted(spans):
                    covered += max(0., min(b, hi)-max(a, pos))
                    pos = max(pos, b)
                if covered >= (hi-lo)*.6:
                    supported.append((d, sorted(spans)))
            if len(supported) < 2:
                continue
            near, spans = supported[0]
            far = supported[1][0]
            if not (near <= 10 and 1 <= far-near <= 30):
                continue
            if not any(near < sign*((pt.x if vertical else pt.y)-bound) < far
                       and lo < (pt.y if vertical else pt.x) < hi for pt in marks):
                continue
            inner, outer = bound+sign*near, bound+sign*far
            edges[side] = inner, outer
            # A short break in the inner route line is a bridge only when
            # artwork supports it. Retain actual relief holes in the last pass.
            for (_, a), (b, _) in zip(spans, spans[1:]):
                if not (lo < a and b < hi and .10 < b-a < .45*(unit.height if vertical else unit.width)):
                    continue
                if any(0 < sign*((pt.x if vertical else pt.y)-bound) < near
                       and a < (pt.y if vertical else pt.x) < b for pt in marks):
                    s, e = sorted((inner, bound))
                    rails.append(Bounds(s, a, e, b) if vertical else Bounds(a, s, b, e))
        # Non-overlapping rectangles preserve corners under odd/even fill.
        l = edges.get("L", (0, frame.left))[1]
        r = edges.get("R", (0, frame.right))[1]
        b = edges.get("B", (frame.bottom, 0))[0]
        t = edges.get("T", (frame.top, 0))[0]
        for side, coords in edges.items():
            a, z = sorted(coords)
            rails.append(Bounds(a, b, z, t) if side in "LR" else Bounds(l, a, r, z))
    cached.rail_key, cached.rails = stamp, tuple(rails)
    return cached.rails


def _recover_open_unit_paths(board, layer, loops):
    """Conservative preview closure of small gaps in repeated .rout profiles."""
    if not layer or Path(layer.name).suffix.lower() not in (".rout",".rou") or len(loops)<2:
        return ()
    drills=[f.center for l in board.layers if _through_drill(l) for f in l.flashes]
    if not drills:
        return ()
    key=(id(loops), tuple((id(l.flashes),len(l.flashes)) for l in board.layers if l.kind==DRILL))
    existing=getattr(layer,"sim_open_cache",None)
    if existing and existing[0]==key:
        return existing[1]
    def cache(value):
        layer.sim_open_cache=(key,value)
        return value
    if len(layer.draws)>16000:
        return cache(())
    base = QPainterPath()
    base.setFillRule(Qt.FillRule.OddEvenFill)
    for loop in loops:
        base.addPath(_polygon_path(loop))
    outside=[p for p in drills if not base.contains(QPointF(p.x,p.y))]
    if len(outside)<max(35,.72*len(drills)):
        return cache(())
    originals=[]
    for d in layer.draws:
        if d.polarity!="D":
            continue
        if d.arc and d.center:
            ps=arc_points(d.start,d.end,d.center,d.clockwise)
            ps[0],ps[-1]=d.start,d.end
            originals.extend(zip(ps,ps[1:]))
        else:
            originals.append((d.start,d.end))
    for grid in (.10,.15,.20):
        def snap(p):
            return Point(round(p.x/grid)*grid, round(p.y/grid)*grid)
        outlines,indices=_chain_loops([tuple(map(snap,pair)) for pair in originals])
        accepted=[]
        for pts,nums in zip(outlines,indices):
            a=_area(pts); b=Bounds.from_points(pts)
            if a<60 or min(b.width,b.height)<4 or max(b.width,b.height)/min(b.width,b.height)>4:
                continue
            raw=[]
            for i,o in enumerate(nums):
                p,q=originals[o]
                if snap(p)!=pts[i]:
                    p,q=q,p
                if raw and q==p:
                    continue
                raw.extend((p,q))
            if not raw or any((p.x-q.x)**2+(p.y-q.y)**2>(grid*1.42)**2
               for p,q in zip(raw[1::2],raw[2::2]+raw[:1])):
                continue
            shape=_polygon_path(raw)
            hits={i for i,p in enumerate(outside) if b.left<p.x<b.right and b.bottom<p.y<b.top
                  and shape.contains(QPointF(p.x,p.y))}
            if len(hits)>=6:
                accepted.append((a,raw,hits))
        for target,_,_ in sorted(accepted,key=lambda q:q[0],reverse=True):
            group=[(points,hits) for area,points,hits in accepted if abs(area-target)<.045*target]
            if len(group)>=4 and len(set().union(*(hits for _,hits in group)))>=.72*len(outside):
                return cache(tuple(points for points,_ in group))
    return cache(())


def _rectangular_panel_cells(layer, loops):
    """Recover exact repeated rectangular cells obscured by shared GM1 lines.

    Altium can overlay outlines, V-score lines and almost coincident geometry
    on one mechanical layer. Rebuild a cell only if it repeats a closed cell
    and four short, local edges independently support its translated bounds.
    """
    if not layer or Path(layer.name).suffix.lower() != ".gm1" or not 5<=len(loops)<=240:
        return None
    cached = getattr(layer,"sim_unit_cache",None)
    if cached and cached[0] == ("rect",id(loops)):
        return cached[1]
    result = None
    items = []
    for ps in loops:
        b=Bounds.from_points(ps)
        m=_area(ps)
        if not any(max(abs(b.left-q.left),abs(b.right-q.right),abs(b.bottom-q.bottom),
                       abs(b.top-q.top)) < .016 and abs(m-n) < .015*max(m,n)
                   for _,q,n in items):
            items.append((ps,b,m))
    seed,box,area = max(items,key=lambda item:item[2])
    rects = [(ps,b) for ps,b,m in items if abs(b.width-box.width)<.02
             and abs(b.height-box.height)<.02 and m >= .995*b.width*b.height]
    def center(b):
        return (b.left+b.right)/2,(b.bottom+b.top)/2
    def inside(x,y,b):
        return b.left+.15 < x < b.right-.15 and b.bottom+.15 < y < b.top-.15
    if area>=.995*box.width*box.height and len(rects)>=4 and min(box.width,box.height)>=5:
        anchors = [(h,m) for ps,h,m in items if 1.<m<.03*area and inside(*center(h),box)]
        if len(anchors)==1:
            mark,mark_area=anchors[0]
            x,y=center(mark)
            dx,dy=x-box.left,y-box.bottom
            horiz,vert=[],[]
            for o in layer.draws:
                if o.arc or o.polarity!="D":
                    continue
                a,b=o.start,o.end
                if abs(a.y-b.y)<.02:
                    horiz.append(((a.y+b.y)/2,*sorted((a.x,b.x))))
                if abs(a.x-b.x)<.02:
                    vert.append(((a.x+b.x)/2,*sorted((a.y,b.y))))
            def supports(lines,axis,lo,hi):
                return any(abs(v-axis)<=.02 and abs(a-lo)<=.02 and abs(z-hi)<=.02
                           for v,a,z in lines)
            all_boxes=[b for _,b in rects]
            recovered=0
            for ps,h,m in items:
                if abs(m-mark_area)>.015*mark_area or abs(h.width-mark.width)>.02 or abs(h.height-mark.height)>.02:
                    continue
                u,v=center(h)
                a,c=u-dx,v-dy
                z,t=a+box.width,c+box.height
                if any(abs(k.left-a)<.05 and abs(k.bottom-c)<.05 for k in all_boxes):
                    continue
                if (supports(horiz,c,a,z) and supports(horiz,t,a,z)
                        and supports(vert,a,c,t) and supports(vert,z,c,t)):
                    all_boxes.append(Bounds(a,c,z,t))
                    recovered+=1
            if recovered:
                cells=[tuple(Point(x,y) for x,y in ((b.left,b.bottom),(b.right,b.bottom),
                          (b.right,b.top),(b.left,b.top))) for b in all_boxes]
                cuts=[ps for ps,b,m in items if m<.35*area]
                result=(tuple(cells),tuple(cuts),recovered)
    layer.sim_unit_cache=(("rect",id(loops)),result)
    return result


def _edge_rail_profiles(board, layer, loops):
    """Preview open edge rails only with edge returns and real tooling holes.

    Legacy .rout drawings may show a long exterior edge and its rounded
    returns without drawing a second long inner line. Use the actual edge
    chain, clipped to the repeated board envelope; close only the rail's
    supported inner side for preview. The Gerber geometry remains untouched.
    """
    if (layer is None or _named(layer, PANEL_OUTLINE_NAME) or len(loops) < 2
            or Path(layer.name).suffix.lower() not in (".rout", ".rou", ".gm1")):
        return ()
    key = (id(loops), tuple((id(l),id(l.flashes),len(l.flashes)) for l in board.layers
                            if l.kind == DRILL))
    cached = layer.sim_rail_cache
    if cached and cached[0] == key:
        return cached[1]
    result = []
    boxes = [Bounds.from_points(ps) for ps in loops]
    unit = max(boxes, key=lambda b:b.width*b.height)
    count = sum(abs(b.width-unit.width)<.05 and abs(b.height-unit.height)<.05 for b in boxes)
    if count < 2:
        layer.sim_rail_cache = (key, ())
        return ()
    recovered = _rectangular_panel_cells(layer,loops)
    frame_loops = recovered[0] if recovered else loops
    frame = Bounds.from_points(p for loop in frame_loops for p in loop)
    drills = [f for l in board.layers if _through_drill(l) for f in l.flashes
              if f.polarity == "D" and 1.3 <= f.aperture.size_x <= 12]
    is_mechanical = Path(layer.name).suffix.lower()==".gm1"
    if len(drills) < 2 and not is_mechanical:
        layer.sim_rail_cache = (key, ())
        return ()
    segments = []
    for draw in layer.draws:
        if draw.polarity != "D":
            continue
        if draw.arc and draw.center is not None:
            pts = arc_points(draw.start,draw.end,draw.center,draw.clockwise)
            pts[0],pts[-1] = draw.start,draw.end
            segments.extend(zip(pts,pts[1:]))
        else:
            segments.append((draw.start,draw.end))
    for swap,sign,edge,lo,hi in (
            (False,-1,frame.bottom,frame.left,frame.right),
            (False,1,frame.top,frame.left,frame.right),
            (True,-1,frame.left,frame.bottom,frame.top),
            (True,1,frame.right,frame.bottom,frame.top)):
        span = hi-lo
        if span < 10:
            continue
        def axes(p):
            return (p.y,sign*(p.x-edge)) if swap else (p.x,sign*(p.y-edge))
        def xy(u,v):
            return Point(edge+sign*v,u) if swap else Point(u,edge+sign*v)
        def node(p):
            return round(p[0],3),round(p[1],3)
        outside = []
        drawn_seam = False
        for a,b in segments:
            x,y = axes(a)
            u,v = axes(b)
            if is_mechanical and max(abs(y),abs(v))<=.02 and min(x,u)<=lo+.04 and max(x,u)>=hi-.04:
                drawn_seam = True
            if min(y,v)<-.001:
                if max(y,v)<=.001:
                    continue
                cross = x+(u-x)*(-y)/(v-y)
                if y < 0:
                    x,y = cross,0.
                else:
                    u,v = cross,0.
            one,two = node((x,y)),node((u,v))
            if one!=two and 0. <= max(y,v) <= 30. and min(x,u)>=lo-.2 and max(x,u)<=hi+.2:
                outside.append((one,two))
        candidates = sorted(( (max(a[1],b[1]), a,b) for a,b in outside
                  if 1 <= min(a[1],b[1]) and abs(a[1]-b[1])<=.04
                  and abs(a[0]-b[0]) >= .8*span),reverse=True)
        if not candidates:
            continue
        depth,a,b = candidates[0]
        ends = [axes(f.center) for f in drills]
        ends = [(u,v) for u,v in ends if lo < u < hi and .25 < v < depth-.25]
        if not drawn_seam and (len(ends)<2 or max(u for u,v in ends)-min(u for u,v in ends)<.35*span):
            continue
        adjacency = defaultdict(set)
        for x,y in outside:
            adjacency[x].add(y)
            adjacency[y].add(x)
        if a[0]>b[0]:
            a,b=b,a

        def walk(start, blocked, side):
            # Follow the outer return toward the inner edge near this end;
            # do not wander through repeated interior notches and tab chains.
            curr = start
            seen = {start,blocked}
            out = [curr]
            width = min(4., .12*span)
            for _ in range(1000):
                if curr[1]<=.05:
                    break
                candidates = [p for p in adjacency[curr] if p not in seen
                              and abs(p[0]-side)<=width and p[1]<=curr[1]+.04]
                if not candidates:
                    # Some Altium corner arcs end a few microns short of
                    # the long edge; keep the original edges and join only
                    # a uniquely corroborated local endpoint.
                    close=[p for p in adjacency if p not in seen and abs(p[0]-side)<=width
                           and p[1]<=curr[1]+.04 and
                           (p[0]-curr[0])**2+(p[1]-curr[1])**2<=.022**2
                           and any(q not in seen for q in adjacency[p])]
                    candidates=close
                if len(candidates)!=1:
                    break
                curr = candidates[0]
                seen.add(curr)
                out.append(curr)
            return out
        left,right = walk(a,b,lo),walk(b,a,hi)
        if min(len(left),len(right))<2 or max(left[-1][1],right[-1][1])>min(3.2,max(1.25,depth*.58)):
            continue
        polygon = tuple(xy(u,v) for u,v in
                        ([(left[-1][0],0.)]+left[::-1]+right+[(right[-1][0],0.)]))
        p = _polygon_path(polygon)
        held = [u for u,v in ends if p.contains(QPointF((q := xy(u,v)).x,q.y))]
        if (drawn_seam and max(left[-1][1],right[-1][1])<=.03) or (
                len(held)>=2 and max(held)-min(held)>=.35*span):
            result.append(polygon)
    layer.sim_rail_cache = (key,tuple(result))
    return layer.sim_rail_cache[1]


def _internal_edge_webs(layer, loops, rails):
    """Restore drawn laminate strips between two routed clearances (preview only).

    Legacy routing artwork can plot all small board profiles as closed paths
    while showing the intervening rails only as two long open edges. Require
    repeated same-sized rows, matching edge pairs, and attachment to independently
    identified external rails. Never connect across the central opening.
    """
    if (Path(layer.name).suffix.lower() not in (".rout", ".rou") or layer.negative
            or len(rails) < 2 or not 8 <= len(loops) <= 256 or len(layer.draws)>9000):
        return ()
    boxes = [Bounds.from_points(ps) for ps in loops]
    ref = max(boxes,key=lambda b:b.width*b.height)
    units = [b for b in boxes if abs(b.width-ref.width)<.03 and abs(b.height-ref.height)<.03]
    if len(units)<8:
        return ()
    support = [Bounds.from_points(ps) for ps in rails]
    result = []
    for swap in (False,True):
        def xy(p):
            return (p.y,p.x) if swap else (p.x,p.y)
        def pt(u,v):
            return Point(v,u) if swap else Point(u,v)
        def bb(b):
            return (b.bottom,b.left,b.top,b.right) if swap else (b.left,b.bottom,b.right,b.top)
        coords=sorted(bb(b) for b in units)
        ulo,uhi=min(b[0] for b in coords),max(b[2] for b in coords)
        vlo,vhi=min(b[1] for b in coords),max(b[3] for b in coords)
        width,height=coords[0][2]-coords[0][0],coords[0][3]-coords[0][1]
        def side(edge,direction):
            candidates=[r for s in support if (r:=bb(s))[3]-r[1] >= .90*(vhi-vlo)
                        and (r[0]<edge-.25 if direction<0 else r[2]>edge+.25)
                        and r[0]-.05<=edge<=r[2]+.05]
            return candidates[0] if len(candidates)==1 else None
        left,right=side(ulo,-1),side(uhi,1)
        if not left or not right:
            continue
        rows=[]
        for b in sorted(coords,key=lambda z:(z[1],z[0])):
            if not rows or abs(rows[-1][0][1]-b[1])>.03:
                rows.append([])
            rows[-1].append(b)
        if len(rows)<3 or any(len(r)!=len(rows[0]) or len(r)<2 or
              any(abs(x[0]-y[0])>.03 or abs(x[2]-y[2])>.03 for x,y in zip(rows[0],r))
              for r in rows):
            continue
        lines=set()
        for d in layer.draws:
            if d.arc or d.polarity!="D":
                continue
            u,v=xy(d.start); x,y=xy(d.end)
            if abs(v-y)<=.006 and abs(u-x)>=1.4*width:
                lines.add((round((v+y)/2,5),round(min(u,x),5),round(max(u,x),5)))
        hits=[]
        for below,above in zip(rows,rows[1:]):
            low,high=below[0][3],above[0][1]
            if not 4. <= high-low <= min(16.,.8*height):
                continue
            pair=[]
            for rail,sgn in ((left,-1),(right,1)):
                def touches(e):
                    return rail[0]-.03<=e[1 if sgn<0 else 2]<=rail[2]+.03
                bot=[e for e in lines if .6<=e[0]-low<=2.8 and touches(e)]
                top=[e for e in lines if .6<=high-e[0]<=2.8 and touches(e)]
                if len(bot)!=1 or len(top)!=1:
                    break
                a,b=bot[0],top[0]
                if (not 2.<=b[0]-a[0]<=12. or max(abs(a[1]-b[1]),abs(a[2]-b[2]))>1.25
                        or min(a[2],b[2])-max(a[1],b[1])<1.4*width):
                    break
                pair.append((a,b))
            if len(pair)==2 and min(pair[1][0][1],pair[1][1][1])-max(pair[0][0][2],pair[0][1][2])>=.6:
                hits.append(pair)
        # Require the same source pattern in at least two row gaps.
        for pair in hits:
            similar=sum(all(abs(a[1]-b[1])<.04 and abs(a[2]-b[2])<.04
                for one,two in zip(pair,h) for a,b in zip(one,two)) for h in hits)
            if similar>=2:
                for a,b in pair:
                    # Fill only the shared, explicitly bounded length; don't
                    # extrapolate corners, endcaps or a missing inner edge.
                    lo,hi=max(a[1],b[1]),min(a[2],b[2])
                    result.append((pt(lo,a[0]),pt(hi,a[0]),pt(hi,b[0]),pt(lo,b[0])))
    return tuple(result)


def _supported_center_web(board, layer, loops, webs):
    """Trace a stepped centre rail only from paired walls, caps and real Marks.

    An empty unit gap is not itself evidence of laminate. Require both raw
    side chains and their end caps, two junctions with verified cross webs,
    and matching copper/mask fiducials in the candidate material.
    """
    if len(webs)<4 or not 8<=len(loops)<=256:
        return ()
    units=[Bounds.from_points(ps) for ps in loops]
    ref=max(units,key=lambda r:r.width*r.height)
    units=[r for r in units if abs(r.width-ref.width)<.03 and abs(r.height-ref.height)<.03]
    if len(units)<8:
        return ()
    web_boxes=[Bounds.from_points(w) for w in webs]
    def unique(values,tol=.004):
        groups=[]
        for v in sorted(values):
            if groups and v-groups[-1][0]<=tol:
                groups[-1].append(v)
            else:
                groups.append([v])
        return [sum(g)/len(g) for g in groups]
    top,mask=[],[]
    for data in board.layers:
        if data.negative or data.kind not in (TOP_COPPER,TOP_MASK):
            continue
        dest=top if data.kind==TOP_COPPER else mask
        dest.extend((f.center,f.aperture.size_x) for f in data.flashes
                    if f.aperture.is_round and .65<=f.aperture.size_x<=2.5 and f.polarity=="D")
    if not top or not mask:
        return ()
    result=[]
    for swap in (False,True):
        def xy(p):
            return (p.y,p.x) if swap else (p.x,p.y)
        def pt(x,y):
            return Point(y,x) if swap else Point(x,y)
        def bb(r):
            return (r.bottom,r.left,r.top,r.right) if swap else (r.left,r.bottom,r.right,r.top)
        boxes=[bb(r) for r in units]
        lo,hi=min(r[0] for r in boxes),max(r[2] for r in boxes)
        low,high=min(r[1] for r in boxes),max(r[3] for r in boxes)
        rows=[]
        for r in sorted(boxes,key=lambda r:(r[1],r[0])):
            if not rows or abs(r[1]-rows[-1][0][1])>.03:
                rows.append([])
            rows[-1].append(r)
        if len(rows)<3 or any(len(r)!=len(rows[0]) or any(abs(a[0]-b[0])>.03 for a,b in zip(r,rows[0]))
                              for r in rows):
            continue
        for u,v in zip(rows[0],rows[0][1:]):
            left,right=u[2],v[0]
            cx=(left+right)/2
            if not (2.5<=right-left<=10 and abs(cx-(lo+hi)/2)<.16*(hi-lo)):
                continue
            marks={(round(x,3),round(y,3)) for p,diam in top for x,y in [xy(p)]
                   if left+.6<x<right-.6 and low+.6<y<high-.6 and any(
                       abs(p.x-m.x)<.005 and abs(p.y-m.y)<.005 and diam+.04<md<=diam+.75
                       for m,md in mask)}
            if len(marks)<2:
                continue
            ws=[bb(b) for b in web_boxes]
            junctions=[(a[1],a[3],a[2],b[0]) for a in ws for b in ws
                       if a[0]<left-5 and b[2]>right+5
                       and abs(a[1]-b[1])<.02 and abs(a[3]-b[3])<.02
                       and left-.015<=a[2]<cx<b[0]<=right+.015]
            if len(junctions)<2:
                continue
            vert,horiz=[],[]
            for d in layer.draws:
                if d.arc or d.polarity!="D":
                    continue
                x,y=xy(d.start); w,z=xy(d.end)
                if abs(x-w)<.005 and left-.015<=x<=right+.015 and abs(y-z)>=.04:
                    vert.append(((x+w)/2,min(y,z),max(y,z)))
                if abs(y-z)<.005 and min(x,w)<=right+.015 and max(x,w)>=left-.015:
                    horiz.append(((y+z)/2,min(x,w),max(x,w)))
            def transverse(y,a,b):
                lowx,highx=sorted((a,b))
                if highx-lowx<=.015:
                    return True
                intervals=sorted((l,r) for line,l,r in horiz if abs(line-y)<.009)
                covered=lowx
                for l,r in intervals:
                    if l<=covered+.009 and r>=covered:
                        covered=r
                    if covered>=highx-.009:
                        return True
                return False
            levels=unique([low,high]+[y for x,a,b in vert for y in (a,b) if low<=y<=high]
                          +[y for a,b,_,_ in junctions for y in (a,b)])
            bands=[]
            for a,b in zip(levels,levels[1:]):
                y=(a+b)/2
                if b-a<.02:
                    continue
                edges=unique(x for x,d,e in vert if d<y<e)
                if not edges:
                    edges=unique(x for d,e,l,r in junctions if d<y<e for x in (l,r))
                if len(edges)!=2 or not (edges[0]+.65<=cx<=edges[-1]-.65):
                    bands=[]
                    break
                bands.append((a,b,*edges))
            if (not bands or abs(bands[0][0]-low)>.012 or abs(bands[-1][1]-high)>.012
                    or not transverse(low,*bands[0][2:]) or not transverse(high,*bands[-1][2:])
                    or any(abs(a[1]-b[0])>.012 or not transverse(a[1],a[2],b[2])
                           or not transverse(a[1],a[3],b[3]) for a,b in zip(bands,bands[1:]))):
                continue
            if any(not any(a<y<b and l+.45<x<r-.45 for a,b,l,r in bands) for x,y in marks):
                continue
            lefts=[pt(x,y) for a,b,l,r in bands for x,y in ((l,a),(l,b))]
            rights=[pt(x,y) for a,b,l,r in reversed(bands) for x,y in ((r,b),(r,a))]
            result.append(tuple(lefts+rights))
    return tuple(result)


def material_bounds(board: Board, *, use_reported: bool = True) -> Bounds | None:
    """Fit the physical outline, not the width of the plotting pen or notes."""
    if use_reported and board.reported_sim_profile is not None:
        return Bounds.from_points(p for c in closed_loop_points(board.reported_sim_profile) for p in c)
    outline = outline_layer(board)
    if outline is not None:
        loops = closed_loop_points(outline)
        if loops:
            bounds = Bounds.from_points(p for loop in loops for p in loop)
            profiles = _edge_rail_profiles(board,outline,loops)
            if profiles:
                bounds = bounds.union(Bounds.from_points(p for loop in profiles for p in loop))
            else:
                for rail in _external_rails(board, outline):
                    bounds = bounds.union(rail)
            return bounds
    boxes = [l.bounds for l in board.layers if l.kind in FAB_KINDS and l.bounds]
    if not boxes:
        return board.bounds
    bound = boxes[0]
    for box in boxes[1:]:
        bound = bound.union(box)
    return bound


def _polygon_path(points):
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(p.x, p.y) for p in points]))
    path.closeSubpath()
    return path


def _artwork_units(board, layer, loops):
    """Identify repeated populated units on legacy mechanical route plots.

    A legacy Gerber .rout may draw the outer panel and each individual board
    as closed boundaries. Parity would interpret these nested outlines as
    giant holes. Restore only repeated outlines supported by distributed
    drill hits that coincide with copper pad flashes. Never infer a cut
    width, and never change the underlying Gerber or Excellon geometry.
    """
    if (layer is None or _named(layer, PANEL_OUTLINE_NAME) or not 3 <= len(loops) <= 256
            or Path(layer.name).suffix.lower() not in (".rout", ".rou")):
        return ()
    stamp = (id(loops), tuple((id(l), id(l.flashes), len(l.flashes), l.kind, l.negative)
                              for l in board.layers))
    cached = layer.sim_unit_cache
    if cached and cached[0] == stamp:
        return cached[1]

    # A single outer frame, with a margin to accept CAM round-off at the edge.
    areas = [_area(loop) for loop in loops]
    boxes = [Bounds.from_points(loop) for loop in loops]
    outer = max(range(len(loops)), key=areas.__getitem__)
    boundary = _polygon_path(loops[outer])
    frame = boxes[outer].expand(.05)
    groups = defaultdict(list)
    for i, (points, box, area) in enumerate(zip(loops, boxes, areas)):
        if (i == outer or area < 25 or area > .5 * areas[outer] or
                box.left < frame.left or box.right > frame.right or
                box.bottom < frame.bottom or box.top > frame.top):
            continue
        # Use the actual outer path, not merely its bounding rectangle, to
        # avoid grouping disjoint boards with a similarly sized artwork loop.
        if not boundary.contains(QPointF((box.left+box.right)*.5, (box.bottom+box.top)*.5)):
            continue
        signature = tuple(sorted((round((p.x-box.left)*20),round((p.y-box.bottom)*20))
                                 for p in points))
        groups[signature].append(i)
    groups = [indices for indices in groups.values() if len(indices) >= 2]
    if not groups:
        layer.sim_unit_cache = (stamp, ())
        return ()
    if not any(_through_drill(l) and l.flashes for l in board.layers):
        layer.sim_unit_cache = (stamp, ())
        return ()
    tolerance = .06
    pads = defaultdict(list)
    def cell(p):
        return round(p.x/tolerance), round(p.y/tolerance)
    for copper in board.layers:
        if copper.kind not in (TOP_COPPER,BOTTOM_COPPER,"顶层焊盘","底层焊盘") or copper.negative:
            continue
        for flash in copper.flashes:
            if flash.polarity == "D":
                pads[cell(flash.center)].append(flash.center)
    witnesses = set()
    for drill in board.layers:
        if not _through_drill(drill):
            continue
        for f in drill.flashes:
            if f.polarity != "D":
                continue
            p = f.center
            x,y = cell(p)
            if any((p.x-q.x)**2+(p.y-q.y)**2 <= tolerance*tolerance
                   for u in range(x-1,x+2) for v in range(y-1,y+2)
                   for q in pads.get((u,v),())):
                witnesses.add(p)
    confirmed = []
    for group in groups:
        supported = []
        for i in group:
            box = boxes[i]
            edge = min(3.,.12*min(box.width,box.height))
            path = _polygon_path(loops[i])
            anchors = [(p.x,p.y) for p in witnesses
                       if box.left+edge <= p.x <= box.right-edge and
                          box.bottom+edge <= p.y <= box.top-edge and
                          path.contains(QPointF(p.x,p.y))]
            if len(anchors) < 4:
                continue
            xs,ys = zip(*anchors)
            if ((max(xs)-min(xs)) < .2*box.width or (max(ys)-min(ys)) < .2*box.height):
                continue
            x,y = anchors[0]
            u,v = max(anchors,key=lambda p:(p[0]-x)**2+(p[1]-y)**2)
            if max(abs((u-x)*(b-y)-(v-y)*(a-x)) for a,b in anchors) < .02*box.width*box.height:
                continue
            supported.append(i)
        # Do not fill unpopulated siblings. At least two matching units must
        # independently pass the proof; repeated empty slots remain holes.
        if len(supported) >= 2:
            confirmed.extend(supported)
    result = tuple(sorted(confirmed))
    layer.sim_unit_cache = (stamp, result)
    return result


def _opposing_route_slots(loops, units):
    """Preview gaps between opposing contours of populated units on a .rout.

    Bound each slot by the actual opposing walls, not the Gerber plotting
    aperture or a full-width rectangular gap. Break the slot wherever walls
    meet or leave the supported width range, preserving connecting material.
    A nearly coincident seam (such as a score) is not a milled slot.
    Return board-space polygons; never modify the CAM job.
    """
    result = []
    min_gap, max_gap = .25, 6.
    for swapped in (False, True):
        outlines = [tuple((p.y,p.x) if swapped else (p.x,p.y) for p in loops[i])
                    for i in units]
        boxes = [(min(x for x,_ in pts),max(x for x,_ in pts),
                  min(y for _,y in pts),max(y for _,y in pts)) for pts in outlines]

        def active_edges(points):
            return [(x,y,u,v) for (x,y),(u,v) in zip(points,points[1:]+points[:1])
                    if abs(v-y) > .000001]

        def facing(edges, mid, low, high, extreme):
            candidates = [(x+(u-x)*(mid-y)/(v-y),x,y,u,v) for x,y,u,v in edges
                          if min(y,v) < mid < max(y,v)]
            if not candidates:
                return None
            _,x,y,u,v = extreme(candidates)
            return x+(u-x)*(low-y)/(v-y),x+(u-x)*(high-y)/(v-y)

        linear = [active_edges(points) for points in outlines]
        for i,(a0,a1,b0,b1) in enumerate(boxes):
            for j,(c0,c1,d0,d1) in enumerate(boxes):
                # Slightly overlapping bounds may come from explicit tabs.
                # A substantial overlap is not a pair of side-by-side units.
                if c0 <= a0 or not (-.8 <= c0-a1 <= max_gap):
                    continue
                lo,hi = max(b0,d0),min(b1,d1)
                if hi-lo < max(4.,.8*min(b1-b0,d1-d0)):
                    continue
                if any(k not in (i,j) and x0 < c0 and x1 > a1
                       and y0 < hi and y1 > lo for k,(x0,x1,y0,y1) in enumerate(boxes)):
                    continue
                ends = sorted({lo,hi} | {y for z in (i,j) for _,y in outlines[z] if lo < y < hi})
                runs = []
                left,right = [],[]
                length = 0.
                for low,high in zip(ends,ends[1:]):
                    mid = (low+high)/2
                    a = facing(linear[i],mid,low,high,max)
                    b = facing(linear[j],mid,low,high,min)
                    valid = bool(a and b and min_gap <= min(b[0]-a[0],b[1]-a[1])
                                 and max(b[0]-a[0],b[1]-a[1]) <= max_gap)
                    if valid:
                        if not left:
                            left.append((a[0],low))
                            right.append((b[0],low))
                        elif left[-1] != (a[0],low) or right[-1] != (b[0],low):
                            # Stepped walls: keep both vertices at the break.
                            left.append((a[0],low))
                            right.append((b[0],low))
                        left.append((a[1],high))
                        right.append((b[1],high))
                        length += high-low
                    elif left:
                        runs.append(left+right[::-1])
                        left,right = [],[]
                if left:
                    runs.append(left+right[::-1])
                if length >= .60*(hi-lo):
                    result.extend(tuple(Point(y,x) if swapped else Point(x,y) for x,y in run)
                                  for run in runs)
    return tuple(result)


def _supplemental_mechanical_voids(board, outline, profile_loops):
    """Combine explicit interior Mechanical contours with a separate Profile.

    Open notches, annotation-only shapes and copper keepouts do not remove
    material. Near-closed routed polygons qualify only with tight endpoints,
    repeat geometry, and no corroborating copper in their interiors.
    """
    if not outline or not profile_loops or _named(outline, PANEL_OUTLINE_NAME):
        return ()
    mechanical=[l for l in board.layers if l is not outline and l.kind in OUTLINE_KINDS
                and ("mechanical" in l.name.lower() or Path(l.name).suffix.lower() in (".gm1",".rout",".rou"))
                and 0<len(l.draws)<=3500]
    copper=[l for l in board.layers if l.kind in (TOP_COPPER,BOTTOM_COPPER,"内层线路")
            and l.object_count and not l.negative]
    if not mechanical or not copper:
        return ()
    stamp=(id(profile_loops),tuple((id(l),id(l.draws),l.object_count) for l in mechanical+copper))
    cached=outline.sim_cutout_cache
    if cached and cached[0]==stamp:
        return cached[1]
    def finish(v):
        outline.sim_cutout_cache=(stamp,v)
        return v
    outer=max(profile_loops,key=_area)
    perimeter=_polygon_path(outer)
    total=_area(outer)
    bounds=Bounds.from_points(outer)
    existing=[Bounds.from_points(q) for q in profile_loops if q is not outer]
    def same(a,b):
        return max(abs(a.left-b.left),abs(a.right-b.right),abs(a.bottom-b.bottom),
                   abs(a.top-b.top))<.07
    candidates=[]
    for layer in mechanical:
        segments=[]
        rings=[]
        for draw in layer.draws:
            if draw.polarity!="D":
                continue
            if draw.arc and draw.center is not None:
                pts=arc_points(draw.start,draw.end,draw.center,draw.clockwise)
                pts[0],pts[-1]=draw.start,draw.end
                if draw.start==draw.end:
                    if (draw.start.x-draw.center.x)**2+(draw.start.y-draw.center.y)**2>=1.25**2:
                        rings.append(pts)
                    continue
                segments.extend(zip(pts,pts[1:]))
            else:
                segments.append((draw.start,draw.end))
        for grid in (.001,.008,.016,.025):
            def snap(p):
                return Point(round(p.x/grid)*grid,round(p.y/grid)*grid)
            found, ids=_chain_loops([tuple(map(snap,pair)) for pair in segments])
            for pts, indices in zip(found,ids):
                if not 8<=_area(pts)<=total*.045:
                    continue
                raw=[]
                for j,num in enumerate(indices):
                    a,b=segments[num]
                    raw.extend((a,b) if snap(a)==pts[j] else (b,a))
                if any((a.x-b.x)**2+(a.y-b.y)**2 > (.038)**2
                       for a,b in zip(raw[1::2],raw[2::2]+raw[:1])):
                    continue
                rings.append(raw)
        for ps in rings:
            box=Bounds.from_points(ps)
            a=_area(ps)
            if a<5 or a>total*.045 or min(box.width,box.height)<2.45:
                continue
            if any(same(box,b) for b in existing) or any(same(box,b) for _,b,_ in candidates):
                continue
            if not all(perimeter.contains(QPointF(p.x,p.y)) for p in ps):
                continue
            if min(box.left-bounds.left,bounds.right-box.right,
                   box.bottom-bounds.bottom,bounds.top-box.top)<.35:
                continue
            candidates.append((ps,box,a))
    repeated=[(ps,b,a) for ps,b,a in candidates if sum(
              abs(c.width-b.width)<.08 and abs(c.height-b.height)<.08 and abs(m-a)<.012*a
              for _,c,m in candidates)>=2]
    if not repeated:
        return finish(())
    # Guard against component/courtyard markings: reject polygons covering
    # material copper on any available board face or inner copper layer.
    px=min(5.,1400/max(bounds.width,bounds.height),
           sqrt(1_100_000/max(bounds.width*bounds.height,1.)))
    size=QSize(ceil(bounds.width*px)+4,ceil(bounds.height*px)+4)
    offset=QPointF(2-bounds.left*px,2+bounds.top*px)
    renderer=LayerRenderer()
    image=_blank(size)
    with QPainter(image) as gp:
        for layer in copper:
            src=_blank(size)
            renderer.paint_image(src,renderer.geometry(layer),px,offset,min_width=0.)
            gp.drawImage(0,0,src)
    result=[]
    for ps,b,_ in repeated:
        q=_polygon_path(ps)
        step=max(.25,min(b.width,b.height)/13)
        count=ink=0
        for i in range(1,ceil(b.width/step)):
            x=b.left+i*step
            for j in range(1,ceil(b.height/step)):
                y=b.bottom+j*step
                if not all(q.contains(QPointF(x+u,y+v)) for u,v in
                           ((0,0),(.15,0),(-.15,0),(0,.15),(0,-.15))):
                    continue
                k,z=round(offset.x()+px*x),round(offset.y()-px*y)
                if 0<=k<size.width() and 0<=z<size.height():
                    count+=1
                    ink += (image.pixel(k,z)>>24)>128
        if count>=16 and ink/count<=.025:
            result.append(ps)
    return finish(tuple(result))


def _stitch_mechanical_outlines(layer, tolerance=.045, *, trim_overruns=False):
    """Join sub-0.05 mm CAM endpoint mismatches without altering drawn edges."""
    trims = _overrun_endpoints(layer.draws) if trim_overruns else {}
    bucket=defaultdict(list)
    def weld(p):
        p = trims.get(p,p)
        x,y=floor(p.x/tolerance),floor(p.y/tolerance)
        for a in range(x-1,x+2):
            for b in range(y-1,y+2):
                for q in bucket.get((a,b),()):
                    if (q.x-p.x)**2+(q.y-p.y)**2<=tolerance*tolerance:
                        return q
        bucket[x,y].append(p)
        return p
    segments=[]
    seen=set()
    for d in layer.draws:
        if d.polarity!="D" or (d.start==d.end and not (d.arc and d.center)):
            continue
        a,z=weld(d.start),weld(d.end)
        if a==z and not (d.start==d.end and d.arc and d.center):
            continue
        pts=arc_points(d.start,d.end,d.center,d.clockwise) if d.arc and d.center else [a,z]
        pts[0],pts[-1]=a,z
        for u,v in zip(pts,pts[1:]):
            if u==v:
                continue
            key=tuple(sorted(((u.x,u.y),(v.x,v.y))))
            if key not in seen:
                seen.add(key)
                segments.append((u,v))
    return _chain_loops(segments)[0]


def _jlccam_bare_panel(board, layer):
    """Simulation-only recovery for an identified JLCCam ROUT (ko) layer.

    Coalesce duplicate strokes and trim line overruns only at existing
    contacts. Accept a one-row array of repeated drilled units and two edge
    rails, with strictly nested disjoint interior contours. Do not infer
    empty space from copper or extend the source routing strokes.
    """
    if (not layer or layer.sim_route_context != "jlccam_bare_ko"
            or layer.negative or layer.regions or layer.flashes
            or not 20 <= len(layer.draws) <= 2200
            or any(d.polarity != "D" for d in layer.draws)):
        return None
    drills = [l for l in board.layers if l.kind == DRILL and not l.negative and l.flashes]
    key = (id(layer.draws),len(layer.draws),
           tuple((id(l),id(l.flashes),len(l.flashes)) for l in drills))
    cache = layer.sim_jlc_rout_cache
    if cache and cache[0] == key:
        return cache[1]
    layer.sim_jlc_rout_cache = (key, None)
    if not drills or sum(len(l.flashes) for l in drills) > 12000:
        return None
    loops = _stitch_mechanical_outlines(layer, tolerance=.003, trim_overruns=True)
    if not 4 <= len(loops) <= 120:
        return None
    def make(c):
        return (c, Bounds.from_points(c), _area(c), _polygon_path(c))
    parts = []
    for c in loops:
        part = make(c)
        _, box, area, path = part
        # Near-coincident return arcs can form a paper-thin loop in some
        # copies of the export. Confirm tiny *filled* area, not just a
        # signed area that could cancel for a real self-intersecting shape.
        if (area < .003 and min(box.width, box.height) > .5
                and area < .002*box.width*box.height):
            fill_area = sum(_area([Point(p.x(),p.y()) for p in poly])
                            for poly in path.simplified().toSubpathPolygons())
            if fill_area < .003:
                continue
        parts.append(part)
    if not parts:
        return None
    primary = max(parts, key=lambda p:p[2])
    c0, b0, a0, _ = primary
    if a0 < 50:
        return None
    units = [p for p in parts if abs(p[1].width-b0.width) <= .05
             and abs(p[1].height-b0.height) <= .05 and abs(p[2]-a0) <= .005*a0]
    if not 2 <= len(units) <= 20:
        return None
    rails = []
    for vertical in (False, True):
        def axes(b):
            return ((b.bottom,b.top,b.left,b.right) if vertical
                    else (b.left,b.right,b.bottom,b.top))
        order = sorted(units, key=lambda p:axes(p[1])[0])
        dims = [axes(p[1]) for p in order]
        expected = dims[1][0]-dims[0][0]
        ends = (dims[0][0], dims[-1][1])
        low, high = dims[0][2:4]
        if (expected <= .0 or any(abs(b[0]-a[0]-expected) > .06 or b[0] < a[1]-.006
                                  for a,b in zip(dims,dims[1:]))
                or any(abs(z[2]-low) > .05 or abs(z[3]-high) > .05 for z in dims)):
            continue
        rails = []
        for p in parts:
            if abs(p[2]-a0) <= 1e-9 or any(p is u for u in units):
                continue
            start,end,near,far = axes(p[1])
            if (abs(start-ends[0]) > .06 or abs(end-ends[1]) > .06
                    or not .4 < far-near < .27*(high-low)
                    or p[2] < .93*(end-start)*(far-near)):
                continue
            if abs(far-low) <= .01 or abs(near-high) <= .01:
                rails.append(p)
        if (len(rails) == 2 and any(abs(axes(q[1])[3]-low) <= .01 for q in rails)
                and any(abs(axes(q[1])[2]-high) <= .01 for q in rails)):
            break
        rails = []
    if not rails:
        return None
    bodies = units + rails
    hits = [QPointF(f.center.x,f.center.y) for l in drills for f in l.flashes
            if f.polarity == "D" and f.aperture.shape == "C"]
    for p in bodies:
        if sum(p[3].contains(h) for h in hits) < (3 if any(p is u for u in units) else 1):
            return None
    holes = []
    for p in parts:
        if any(p is b for b in bodies):
            continue
        owners = [u for u in units if u[3].contains(p[3])]
        if (len(owners) != 1 or p[2] > .15*owners[0][2]
                or any(p[3].intersects(h[3]) for h in holes)):
            return None
        holes.append(p)
    result = tuple(p[0] for p in bodies), tuple(p[0] for p in holes), len(units)
    layer.sim_jlc_rout_cache = (key,result)
    return result


def _merge_overlapping_runs(layer):
    """Coalesce parallel overlapping runs; never span a positive gap."""
    grouped = defaultdict(list)
    lines = []
    for d in layer.draws:
        a,z = d.start,d.end
        if d.arc or a == z:
            lines.append(d)
        elif abs(a.x-z.x) < .002:
            grouped[True].append(((a.x+z.x)/2, min(a.y,z.y), max(a.y,z.y), d))
        elif abs(a.y-z.y) < .002:
            grouped[False].append(((a.y+z.y)/2, min(a.x,z.x), max(a.x,z.x), d))
        else:
            lines.append(d)
    for vertical,entries in grouped.items():
        groups = []
        for x,a,b,d in sorted(entries,key=lambda it:it[:3]):
            if not groups or abs(groups[-1][0]-x) > .002:
                groups.append((x,[]))
            groups[-1][1].append((a,b,d))
        for x,edges in groups:
            spans = []
            for a,b,d in sorted(edges,key=lambda it:it[:2]):
                if not spans or spans[-1][1]-a < .001:
                    spans.append([a,b,d])
                else:
                    spans[-1][1] = max(spans[-1][1], b)
            for a,b,d in spans:
                u,v = (Point(x,a),Point(x,b)) if vertical else (Point(a,x),Point(b,x))
                lines.append(Draw(u,v,d.aperture))
    return Layer(layer.name,layer.kind,draws=lines)


def _peripheral_support(layer, loops):
    """One C/U-shaped frame and disjoint boards drawn in the same profile.

    Joining collinear overlaps may reveal a *thin*, fully closed support,
    not an enclosing plate. Require repeated units, distributed tooling and
    positive tab evidence. Do not use copper extent to cast a rectangle.
    """
    if (layer.kind != "板框" or Path(layer.name).suffix.lower() not in (".gm1", ".gko")
            or layer.negative or layer.regions or _named(layer, PANEL_OUTLINE_NAME)
            or not 5 <= len(loops) <= 300 or not 20 <= len(layer.draws) <= 2500
            or any(d.polarity != "D" for d in layer.draws)):
        return None
    span = Bounds.from_points(p for d in layer.draws for p in (d.start,d.end))
    area = span.width*span.height
    items = [(p, Bounds.from_points(p), _area(p)) for p in loops]
    _, ref, largest = max(items, key=lambda it:it[2])
    if not .02*area < largest < .40*area:
        return None
    units = [p for p,b,a in items if abs(b.width-ref.width)<.05 and
             abs(b.height-ref.height)<.05 and abs(a-largest)<.01*largest]
    if not 2 <= len(units) <= 32 or len(units)*largest < .32*area:
        return None
    frames = []
    merged = _merge_overlapping_runs(layer)
    for ps in _stitch_mechanical_outlines(merged,.015):
        b = Bounds.from_points(ps)
        if (.04*area < _area(ps) < .30*area and
                b.width > .98*span.width and b.height > .98*span.height):
            frames.append(ps)
    if len(frames) != 1:
        return None
    frame = frames[0]
    shape = _polygon_path(frame)
    paths = [_polygon_path(ps) for ps in units]
    if any(shape.intersects(path) for path in paths):
        return None
    holes, centers = [], []
    for p,b,a in items:
        if p in units:
            continue
        if a > .20*largest:
            return None
        if a < .01*b.width*b.height:  # retraced, nearly zero-width strokes
            continue
        if any(abs(b.left-c.left)<.02 and abs(b.right-c.right)<.02 and
               abs(b.bottom-c.bottom)<.02 and abs(b.top-c.top)<.02 for _,c in holes):
            continue
        holes.append((p,b))
        if 1 <= min(b.width,b.height) and max(b.width,b.height) <= 10 and shape.contains(_polygon_path(p)):
            centers.append(Point((b.left+b.right)/2, (b.bottom+b.top)/2))
    anchors = Bounds.from_points(centers)
    if not anchors or max(anchors.width/span.width, anchors.height/span.height) < .25:
        return None
    # Some exports plot the same bite row twice at sub-stroke offsets.
    # Count it once; it must still pass pitch and contact checks.
    marks = []
    for d in layer.draws:
        if not d.arc or d.center is None:
            continue
        if not any(abs(d.center.x-e.center.x)<.02 and abs(d.center.y-e.center.y)<.02
                   and abs(d.start.x-e.start.x)<.02 and abs(d.start.y-e.start.y)<.02
                   and abs(d.end.x-e.end.x)<.02 and abs(d.end.y-e.end.y)<.02
                   and d.clockwise == e.clockwise for e in marks):
            marks.append(d)
    unique = Layer(layer.name,layer.kind,draws=marks)
    tabs,_,touched = _scaffold_tabs(unique,frame,units)
    side_tabs,_,side_touched = _scaffold_tabs(unique,frame,units,rotate=True)
    if len(touched | side_touched) != len(units):
        return None
    return [frame, *units], tabs+side_tabs, [p for p,_ in holes]


def _scaffold_tabs(layer, scaffold, unit_loops, *, rotate=False):
    """Resolve matching U-ends with independent mouse-bite and contact evidence."""
    def turn(p):
        return Point(-p.y,p.x)
    def path_for(ps):
        return _polygon_path([turn(p) for p in ps] if rotate else ps)
    shape = path_for(scaffold)
    paths = [path_for(ps) for ps in unit_loops]
    arcs=[]
    bites=[]
    for d in layer.draws:
        if not d.arc or d.center is None or d.polarity!="D":
            continue
        if rotate:
            d = Draw(turn(d.start), turn(d.end), d.aperture, True, d.clockwise, turn(d.center))
        radius=((d.start.x-d.center.x)**2+(d.start.y-d.center.y)**2)**.5
        if d.start==d.end:
            if .20<=radius<=.55:
                bites.append((d.center,radius))
        elif (.35<=radius<=1.5 and abs(d.start.x-d.end.x)<.012
              and abs(d.start.x-d.center.x)<.012
              and abs(abs(d.end.y-d.start.y)-2*radius)<.02):
            ps=arc_points(d.start,d.end,d.center,d.clockwise)
            mx=ps[len(ps)//2].x
            arcs.append((d,radius,ps,mx>d.center.x))
    tabs,used=[],set()
    touched=set()
    for d,r,ps,right_bulge in arcs:
        if not right_bulge:
            continue
        a=d.center
        for e,k,qs,points_right in arcs:
            z=e.center
            if points_right or not 3.5<=z.x-a.x<=12 or abs(a.y-z.y)>.028 or abs(k-r)>.022:
                continue
            row=sorted(((p.x,p,rad) for p,rad in bites
                       if a.x+r*.7<p.x<z.x-r*.7 and abs(p.y-a.y)<=r+.03),key=lambda q:q[0])
            if len(row)<3 or max(p.y for _,p,_ in row)-min(p.y for _,p,_ in row)>.022:
                continue
            pitches=[q[0]-p[0] for p,q in zip(row,row[1:])]
            if min(pitches)<.50 or max(pitches)>1.8 or max(pitches)-min(pitches)>.06:
                continue
            x=(a.x+z.x)/2
            top=QPointF(x,a.y+r+.18)
            bot=QPointF(x,a.y-r-.18)
            contacts=tuple(i for i,p in enumerate(paths) if
                           (shape.contains(top) and p.contains(bot)) or
                           (shape.contains(bot) and p.contains(top)))
            if len(contacts)!=1:
                continue
            # Keep tab's rounded ends. Overlap each neighboring surface
            # across the narrow plotting stroke offset to avoid a seam.
            left=ps if ps[0].y<ps[-1].y else ps[::-1]
            right=qs if qs[0].y>qs[-1].y else qs[::-1]
            contour=[Point(left[0].x,left[0].y-.18),*left,
                     Point(left[-1].x,left[-1].y+.18),Point(right[0].x,right[0].y+.18),
                     *right,Point(right[-1].x,right[-1].y-.18)]
            tabs.append(tuple(contour))
            used.update((p,rad) for _,p,rad in row)
            touched.update(contacts)
            break
    if rotate:
        tabs = [tuple(Point(p.y,-p.x) for p in ps) for ps in tabs]
        used = {(Point(p.y,-p.x),r) for p,r in used}
    return tabs,used,touched


def _separate_panel_material(board, outline, profile_loops):
    """A dedicated Profile can be the shipping envelope, not sheet material.

    Reconstruct the preview only when the other mechanical layer carries
    (1) a closed outer scaffold matching Profile, (2) repeated full unit
    contours and (3) tabs defined by opposing U ends and matching bite rows.
    Unrelated mechanical drawings and unconfirmed clearances stay untouched.
    """
    if not outline or not profile_loops or _named(outline, PANEL_OUTLINE_NAME):
        return None
    layers=[l for l in board.layers if l is not outline and l.kind in OUTLINE_KINDS
            and ("mechanical" in l.name.lower() or Path(l.name).suffix.lower()==".gm1")
            and 30<=len(l.draws)<=2500]
    if not layers:
        return None
    stamp=(id(profile_loops),tuple((id(l),id(l.draws),len(l.draws)) for l in layers))
    cached=outline.sim_scaffold_cache
    if cached and cached[0]==stamp:
        return cached[1]
    def finish(result):
        outline.sim_scaffold_cache=(stamp,result)
        return result
    envelope=max(profile_loops,key=_area)
    outer_box=Bounds.from_points(envelope)
    total=_area(envelope)
    if total<=0:
        return finish(None)
    def close_box(a,b):
        return max(abs(a.left-b.left),abs(a.right-b.right),abs(a.bottom-b.bottom),
                   abs(a.top-b.top)) <= .20
    for layer in layers:
        found=[(ps,Bounds.from_points(ps),_area(ps)) for ps in _stitch_mechanical_outlines(layer)]
        frames=[(ps,b,a) for ps,b,a in found if .05*total<a<.65*total and close_box(b,outer_box)]
        if len(frames)!=1:
            continue
        scaffold,fbox,farea=frames[0]
        possible=[(ps,b,a) for ps,b,a in found if ps is not scaffold and .08*total<=a<=.42*total
                  and b.left>=outer_box.left-.20 and b.right<=outer_box.right+.20
                  and b.bottom>=outer_box.bottom-.20 and b.top<=outer_box.top+.20]
        if len(possible)<3 or len(possible)>32:
            continue
        _,ref,area=max(possible,key=lambda v:v[2])
        choices=[(p,b,a) for p,b,a in possible if abs(b.width-ref.width)<.10 and
                 abs(b.height-ref.height)<.10 and abs(a-area)<.01*area]
        if len(choices)<3 or sum(a for _,_,a in choices)+farea>total*1.01:
            continue
        # A consistent row of disjoint repeated board contours, not courtyard
        # or score drawings. Tab logic below requires real edge attachments.
        choices.sort(key=lambda v:v[1].left)
        boxes=[b for _,b,_ in choices]
        if any(abs(b.bottom-ref.bottom)>.10 or abs(b.top-ref.top)>.10 for b in boxes):
            continue
        steps=[q.left-p.left for p,q in zip(boxes,boxes[1:])]
        if min(steps)<.7*ref.width or max(steps)-min(steps)>.10:
            continue
        unit_loops=[ps for ps,_,_ in choices]
        paths=[_polygon_path(ps) for ps in unit_loops]
        if any(path.intersected(other).boundingRect().width()>.30
               and path.intersected(other).boundingRect().height()>.30
               for j,path in enumerate(paths) for other in paths[j+1:]):
            continue
        tabs,used,touched = _scaffold_tabs(layer,scaffold,unit_loops)
        if len(touched)!=len(unit_loops) or len(tabs)<len(unit_loops):
            continue
        return finish((tuple([scaffold]+unit_loops+tabs), tuple(sorted(used,key=lambda t:(t[0].x,t[0].y))),
                       len(unit_loops),len(tabs)))
    return finish(None)


def _rail_edge_notches(board, outline, loops):
    """Recover repeated rectangular U cuts on already drawn rail boundaries.

    The laminate loop can close straight across the mouth of a drawn notch
    when that edge is shared with a subboard. Use the three original sides;
    neither a plotted line width nor an unconnected annotation is a router.
    """
    if (outline.kind != "板框" or outline.negative or outline.regions
            or _named(outline, PANEL_OUTLINE_NAME) or outline.sim_cache.support
            or not 4 <= len(loops) <= 128 or not 12 <= len(outline.draws) <= 2500
            or not (outline.file_function[:1] == ("profile",)
                    or Path(outline.name).suffix.lower() in (".gm1", ".gko", ".gml"))):
        return ()
    copper = [l for l in board.layers if l.kind in (TOP_COPPER, BOTTOM_COPPER, "内层线路")]
    drills = [l for l in board.layers if _through_drill(l)]
    if not {TOP_COPPER, BOTTOM_COPPER} <= {l.kind for l in copper if l.object_count} or not drills:
        return ()
    if any(l.negative for l in copper) or any(d.polarity != "D" for d in outline.draws):
        return ()
    stamp = (id(loops), tuple((id(l), id(l.draws), id(l.flashes), id(l.regions), l.object_count)
                              for l in copper + drills))
    memo = outline.sim_cache.rail_cuts
    if memo and memo[0] == stamp:
        return memo[1]

    def finish(result):
        outline.sim_cache.rail_cuts = (stamp, result)
        return result

    def close(a, b, tol=.004):
        return abs(a - b) <= tol

    sides = [(Bounds.from_points(ps), ps, _polygon_path(ps)) for ps in loops]
    frame = Bounds.from_points(p for ps in loops for p in ps)
    h = [d for d in outline.draws if not d.arc and close(d.start.y, d.end.y)]
    v = [d for d in outline.draws if not d.arc and close(d.start.x, d.end.x)]
    raw_cuts = []
    for d in h:
        u, w = sorted((d.start, d.end), key=lambda p: p.x)
        width = w.x-u.x
        if not 1.5 <= width <= 12.:
            continue

        def leg(corner):
            nearby = [other for other in outline.draws if other is not d
                      and (close(other.start.x, corner.x) and close(other.start.y, corner.y)
                           or close(other.end.x, corner.x) and close(other.end.y, corner.y))]
            if len(nearby) != 1:
                return None
            other, = nearby
            if other not in v or other.aperture != d.aperture:
                return None
            return max((other.start, other.end), key=lambda p: abs(p.y-corner.y))

        a,z = leg(u),leg(w)
        if not a or not z or not close(a.y,z.y):
            continue
        mouth, tip = (a.y+z.y)*.5, (u.y+w.y)*.5
        depth = abs(tip-mouth)
        if not .50 <= depth <= min(3.,.8*width):
            continue
        direction = 1 if tip>mouth else -1
        midx = (u.x+w.x)*.5
        rails = [(r, rp) for r,_,rp in sides
                 if r.width>=max(.70*frame.width, 8*r.height) and 2.5<=r.height<=15.
                 and depth<=.55*r.height and close(mouth,r.bottom if direction>0 else r.top)
                 and r.left+.1<=u.x<w.x<=r.right-.1
                 and all(rp.contains(QPointF(x,tip-.04*direction)) for x in (u.x+.04,midx,w.x-.04))]
        if len(rails) != 1:
            continue
        rail,_ = rails[0]
        if not any(d.aperture == line.aperture and close(line.start.y,mouth)
                   and abs(line.end.x-line.start.x)>=.88*rail.width
                   and min(line.start.x,line.end.x)<=u.x<w.x<=max(line.start.x,line.end.x)
                   for line in h):
            continue
        units = [unit for unit,_,vp in sides
                 if 12.<=unit.width<.52*rail.width and unit.height>=10.
                 and close(mouth,unit.top if direction>0 else unit.bottom)
                 and unit.left+.1<=u.x<w.x<=unit.right-.1
                 and all(vp.contains(QPointF(x,mouth-.05*direction)) for x in (u.x,midx,w.x))]
        if len(units)!=1:
            continue
        unit, = units
        cut = (u.x, min(mouth,tip), w.x, max(mouth,tip))
        raw_cuts.append((cut,rail,unit,mouth,direction,depth))

    def peers(c):
        cut,rail,unit,y,side,depth = c
        return {b for a,r,b,t,sgn,v in raw_cuts
                if r==rail and close(t,y,.02) and side==sgn and close(v,depth,.03)
                and close(b.width,unit.width,.03) and close(b.height,unit.height,.03)
                and close(a[2]-a[0],cut[2]-cut[0],.03)
                and close(a[0]-b.left,cut[0]-unit.left,.03)}
    candidates = sorted({c[0] for c in raw_cuts if len(peers(c))>=3})
    if not candidates or len(candidates)>256:
        return finish(())
    # Odd-even holes are safe only when the incoming cuts are disjoint.
    if any(max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])
           for i,a in enumerate(candidates) for b in candidates[i+1:]):
        return finish(())

    # Check the actual positive artwork, not silk or the small drawing pen.
    # Crop validation rasters locally; do not create a high-DPI whole panel.
    renderer=LayerRenderer()
    layers=[(l,renderer.geometry(l)) for l in copper+drills if l.object_count]
    safe=[]
    for l,b,r,t in candidates:
        inset, px = .10, 40.
        size=QSize(floor((r-l-2*inset)*px), floor((t-b-2*inset)*px))
        origin=QPointF(-(l+inset)*px,(t-inset)*px)
        bounds=Bounds(l+inset,b+inset,r-inset,t-inset)
        for _, geom in layers:
            img=_blank(size)
            renderer.paint_image(img,geom,px,origin,cull=bounds,min_width=0.)
            if any(img.pixel(x,y)>>24 for y in range(size.height()) for x in range(size.width())):
                break
        else:
            safe.append(Bounds(l,b,r,t))
    return finish(tuple(safe))


def board_path(board, to_screen) -> QPainterPath | None:
    """Even-odd fill handles nested slots on single boards and disjoint arrays."""
    layer = board.reported_sim_profile or outline_layer(board)
    loops = closed_loop_points(layer) if layer else []
    recovered_panel = _jlccam_bare_panel(board, layer)
    if not loops and recovered_panel is None:
        return None
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)

    def add(contours):
        for loop in contours:
            path.addPolygon(QPolygonF([to_screen(p.x, p.y) for p in loop]))
            path.closeSubpath()

    if layer is board.reported_sim_profile:
        # Explicit finite Profile: its nested contours, not copper clearances,
        # define through cutouts. Do not run recovery heuristics on this shape.
        add(loops)
        return path
    if recovered_panel is not None:
        bodies, holes, _ = recovered_panel
        for contour in bodies:
            piece = QPainterPath()
            piece.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in contour]))
            piece.closeSubpath()
            path = path.united(piece)
        path.setFillRule(Qt.FillRule.OddEvenFill)
        add(holes)
        return path
    units = set(_artwork_units(board, layer, loops))
    recovered = _rectangular_panel_cells(layer,loops)
    if layer.sim_cache.support:
        plates, bridges, holes = layer.sim_cache.support
        for contour in plates + bridges:
            piece = QPainterPath()
            piece.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in contour]))
            piece.closeSubpath()
            path = path.united(piece)
        cut = QPainterPath()
        for hole in holes:
            cut.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in hole]))
            cut.closeSubpath()
        path = path.subtracted(cut)
    elif recovered is None:
        add(loop for index, loop in enumerate(loops) if index not in units)
    else:
        cells,cuts,_ = recovered
        # Merge the tiny overlaps of cells sharing a V-score seam into one
        # strip per column before using the exact inner hole contours.
        strips=[]
        boxes=sorted((Bounds.from_points(points) for points in cells),
                     key=lambda b:(round(b.left,2),b.bottom))
        for box in boxes:
            if (strips and abs(strips[-1].left-box.left)<.02
                    and abs(strips[-1].right-box.right)<.02
                    and box.bottom<=strips[-1].top+.006):
                strips[-1]=strips[-1].union(box)
            else:
                strips.append(box)
        for box in strips:
            path.addRect(QRectF(to_screen(box.left,box.top),
                                to_screen(box.right,box.bottom)).normalized())
        inner_cuts, exterior_cuts = [], []
        for contour in cuts:
            bb=Bounds.from_points(contour)
            center=to_screen((bb.left+bb.right)/2,(bb.bottom+bb.top)/2)
            if path.contains(center):
                inner_cuts.append(contour)
            else:
                exterior_cuts.append(contour)
        add(inner_cuts)
    open_units = () if units or recovered else _recover_open_unit_paths(board,layer,loops)
    if open_units:
        # These cells are disjoint from the known rails and contain the small
        # explicit contours; parity keeps those internal slots cut through.
        add(open_units)
    profiles = _edge_rail_profiles(board,layer,loops)
    if profiles:
        support = QPainterPath()
        support.setFillRule(Qt.FillRule.WindingFill)
        for loop in profiles:
            support.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in loop]))
            support.closeSubpath()
        if recovered is None:
            path = path.united(support)
        else:
            path.addPath(support)
            add(c for c in exterior_cuts if all(support.contains(to_screen(p.x,p.y)) for p in c))
    else:
        for rail in _external_rails(board, layer):
            path.addRect(QRectF(to_screen(rail.left, rail.top),
                                to_screen(rail.right, rail.bottom)).normalized())
    webs = _internal_edge_webs(layer, loops, profiles)
    for contour in (*webs, *_supported_center_web(board, layer, loops, webs)):
        piece = QPainterPath()
        piece.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in contour]))
        piece.closeSubpath()
        path = path.united(piece)
    if _named(layer, PANEL_OUTLINE_NAME):
        # A generated panel is a solid sheet with real route paths and tabs.
        # The area inside each cell bbox but outside its unit profile (incl.
        # nested slots) is void. Never erase a connecting tab in a cell gap.
        profiles = [closed_loop_points(l) for l in board.layers if l is not layer
                    and (l.kind == "板框" or "unit_outline" in l.name.lower())
                    and not any(_named(l, k) for k in ("panel_route", "panel_vcut", "panel_rails"))]
        units = max(profiles, key=lambda ls: max(map(_area, ls), default=0), default=[])
        if units:
            boxes = [Bounds.from_points(loop) for loop in units]
            largest = max(box.width * box.height for box in boxes)
            for box in boxes:
                if box.width * box.height >= largest * 0.99999:
                    path.addRect(QRectF(to_screen(box.left, box.top),
                                        to_screen(box.right, box.bottom)).normalized())
            add(units)
    if units and not _named(layer, PANEL_OUTLINE_NAME):
        cached = layer.sim_unit_cache
        if len(cached) < 3:
            cached = (*cached, _opposing_route_slots(loops, sorted(units)))
            layer.sim_unit_cache = cached
        slots = cached[2]
        if slots:
            cut = QPainterPath()
            cut.setFillRule(Qt.FillRule.WindingFill)
            for slot in slots:
                cut.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in slot]))
                cut.closeSubpath()
            path = path.subtracted(cut)
    extra = _supplemental_mechanical_voids(board,outline=layer,profile_loops=loops)
    if extra:
        cut = QPainterPath()
        cut.setFillRule(Qt.FillRule.WindingFill)
        for loop in extra:
            island=QPainterPath()
            island.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in loop]))
            island.closeSubpath()
            cut=cut.united(island)
        path=path.subtracted(cut)
    assembly = _separate_panel_material(board, layer, loops)
    if assembly:
        plates,bites,_,_ = assembly
        material = QPainterPath()
        material.setFillRule(Qt.FillRule.WindingFill)
        for poly in plates:
            part = QPainterPath()
            part.addPolygon(QPolygonF([to_screen(p.x,p.y) for p in poly]))
            part.closeSubpath()
            material = material.united(part)
        path = path.intersected(material)
        holes = QPainterPath()
        holes.setFillRule(Qt.FillRule.WindingFill)
        for p,r in bites:
            holes.addEllipse(QRectF(to_screen(p.x-r,p.y+r),
                                   to_screen(p.x+r,p.y-r)).normalized())
        path = path.subtracted(holes)
    slots = _rail_edge_notches(board,layer,loops)
    if slots and path.fillRule() == Qt.FillRule.OddEvenFill:
        cut=QPainterPath()
        for box in slots:
            cut.addRect(QRectF(to_screen(box.left,box.top),
                               to_screen(box.right,box.bottom)).normalized())
        # A notch may meet a material seam. contains() rejects such boundary
        # contacts; require the area outside laminate to be exactly empty.
        # Adding disjoint odd-even holes preserves all remote source edges.
        if cut.subtracted(path).isEmpty():
            path.addPath(cut)
    return path


def _blank(size: QSize) -> QImage:
    im = QImage(size, _FMT)
    if im.isNull():
        raise OSError("图像缓冲区不可用，请减小导出尺寸。")
    im.fill(Qt.GlobalColor.transparent)
    return im


def _needs_inference(board, layer) -> bool:
    # A copper keep-out on a well-defined single board is not a routed hole.
    if not layer or _named(layer, PANEL_OUTLINE_NAME) or len(closed_loop_points(layer)) != 1:
        return False
    if any(k in layer.name.lower() for k in ("panel", "拼板")):
        return True
    return any((l.kind in OUTLINE_KINDS and len(l.draws) > 4
                and any(k in l.name.lower() for k in ("mechanical", ".rout", ".rou", "锣程"))
                and not closed_loop_points(l)) for l in board.layers)


def material_mask(board):
    """Estimate material only on ambiguous panels with a solitary outer frame.

    A bounded raster and a sparse-artwork guard avoid unbounded allocations
    and avoid mistaking an ordinary trace-only layer for the board itself.
    The result, including a negative result, is cached independent of eye icons.
    """
    if board.reported_sim_profile is not None:
        return None
    layer = outline_layer(board)
    if _jlccam_bare_panel(board, layer) is not None or not _needs_inference(board, layer):
        return None
    key = tuple((id(l), l.object_count, l.kind) for l in board.layers)
    if isinstance(layer.sim_material_cache, tuple) and layer.sim_material_cache[0] == key:
        return layer.sim_material_cache[1]
    bounds = material_bounds(board)
    if not bounds or min(bounds.width, bounds.height) <= 1.e-8:
        return None
    px = min(MATERIAL_PX_PER_MM, 4096 / max(bounds.width, bounds.height),
             sqrt(2_000_000 / (bounds.width * bounds.height)))
    size = QSize(max(1, ceil(bounds.width * px)), max(1, ceil(bounds.height * px)))
    offset = QPointF(-bounds.left * px, bounds.top * px)
    renderer = LayerRenderer()
    image = _blank(size)
    with QPainter(image) as p:
        for art in board.layers:
            if art.kind in FAB_KINDS and art.object_count:
                bitmap = _blank(size)
                renderer.paint_image(bitmap, renderer.geometry(art), px, offset, min_width=0.0)
                p.drawImage(0, 0, bitmap)
    grow = int(round(MATERIAL_GROW_MM * px))
    # Two separable passes cover *all* intervening pixels, not just 9 copies
    # spaced apart by 1.2 mm, which made thin isolated tracks look like combs.
    if grow:
        for horizontal in (True, False):
            grown = _blank(size)
            with QPainter(grown) as gp:
                for delta in range(-grow, grow + 1):
                    gp.drawImage(delta if horizontal else 0, 0 if horizontal else delta, image)
            image = grown
    xs, ys = range(0, size.width(), 2), range(0, size.height(), 2)
    covered = sum((image.pixel(x, y) >> 24) > 128 for y in ys for x in xs)
    share = covered / max(1, len(xs) * len(ys))
    outline_area = _area(closed_loop_points(layer)[0])
    result = None
    if share >= MATERIAL_MIN_SHARE * outline_area / (bounds.width * bounds.height):
        result = (image, (bounds.left, bounds.top-size.height()/px,
                          bounds.left+size.width()/px, bounds.top))
    layer.sim_material_cache = (key, result)
    return result


def tint(bitmap: QImage, color: str) -> QImage:
    """Re-colour a layer bitmap using only its alpha."""
    out = _blank(bitmap.size())
    out.fill(QColor(color))
    with QPainter(out) as p:
        p.setCompositionMode(_MODE.CompositionMode_DestinationIn)
        p.drawImage(0, 0, bitmap)
    return out


def _through_drill(layer):
    return layer.kind == DRILL and layer.drill_depth in ("", "through")


def _blind_face(board, layer):
    if layer.drill_depth != "blind" or not layer.drill_span:
        return None
    # Prefer the declared bottom copper number. A declared through drill can
    # identify it in a partial job, but an inner-copper maximum cannot.
    bottom = {l.copper_level for l in board.layers if l.kind == BOTTOM_COPPER and l.copper_level}
    if not bottom:
        bottom = {l.drill_span[1] for l in board.layers
                  if l.drill_depth == "through" and l.drill_span and l.drill_span[0] == 1}
    last = next(iter(bottom)) if len(bottom) == 1 else None
    first, end = layer.drill_span
    if first == end or (last is not None and end > last):
        return None
    if first == 1 and end != last:
        return "top"
    if first > 1 and end == last:
        return "bottom"
    return None


def _face(board, side):
    if side not in ("top", "bottom"):
        raise ValueError("板面只能是 top 或 bottom。")
    prefix = "顶层" if side == "top" else "底层"
    layers = [l for l in board.layers if l.visible and l.object_count]
    copper = [l for l in layers if l.kind in (prefix+"线路", prefix+"焊盘")]
    mask = [l for l in layers if l.kind == prefix+"阻焊"]
    notes = []
    if not any(l.kind == prefix+"阻焊" and l.object_count for l in board.layers):
        for fallback in ("焊盘", "钢网"):
            mask = [l for l in layers if l.kind == prefix+fallback]
            if mask:
                notes.append(f"缺少{prefix}阻焊，开窗按{fallback}示意")
                break
        if not mask:
            notes.append(f"缺少{prefix}阻焊，未推测焊盘开窗")
    # Some legacy CAM jobs ship tracks and mask but *no* flashed pads/pours.
    # Show openings as a proxy there, rather than erasing the entire pad set.
    copper_complete = any(l.flashes or l.regions or l.kind == prefix+"焊盘"
                           for l in copper)
    if mask and not copper_complete:
        notes.append(f"{prefix}铜形不完整或隐藏，金色仅表示开窗")
    return (layers, copper, mask, [l for l in layers if l.kind == prefix+"丝印"],
            copper_complete, notes)


def _profile_warning(board, outline):
    """Check independent, uncropped positive art. Never add material here."""
    if outline.kind != "板框" or _named(outline, PANEL_OUTLINE_NAME):
        return ""
    cache = outline.sim_cache
    stamp = tuple((id(l), l.kind, l.negative, id(l.draws), id(l.flashes),
                   id(l.regions), l.object_count) for l in board.layers)
    if cache.review and cache.review[0] == stamp:
        return cache.review[1]
    message = ""
    points = set()
    for layer in board.layers:
        if layer.negative or not (layer.kind in (TOP_COPPER, BOTTOM_COPPER,
                "顶层焊盘", "底层焊盘", "内层线路") or _through_drill(layer)):
            continue
        for items in (layer.flashes, layer.draws):
            for obj in items[::max(1, ceil(len(items)/48))]:
                if obj.polarity == "D":
                    points.add(obj.center if items is layer.flashes else obj.start)
        # Include positive areas (including copper pours with no flashes).
        # Distribute probes over their actual polygon, not its bounding box.
        for reg in layer.regions[::max(1, ceil(len(layer.regions)/24))]:
            if reg.polarity != "D" or not reg.contours:
                continue
            region = QPainterPath()
            for ps in reg.contours:
                region.addPath(_polygon_path(ps))
            box = region.boundingRect()
            for u in (.15, .5, .85):
                for v in (.15, .5, .85):
                    x,y = box.left()+box.width()*u, box.top()+box.height()*v
                    if region.contains(QPointF(x,y)):
                        points.add(Point(x,y))
    if points and sum(map(len, cache.loops)) < 100000:
        shape = board_path(board, QPointF)
        if shape is not None:
            missed = sum(not shape.contains(QPointF(p.x,p.y)) for p in points)
            if missed >= max(3, .15*len(points)):
                bb = material_bounds(board)
                # A single registration target or construction line outside
                # the board does not justify declaring the entire body lost.
                xs,ys = sorted(p.x for p in points), sorted(p.y for p in points)
                i = len(points)//10
                if missed > .65*len(points) and bb and (
                        bb.width < .65*(xs[-1-i]-xs[i]) or bb.height < .65*(ys[-1-i]-ys[i])):
                    message = "已闭合轮廓明显小于线路或钻孔范围，可能只识别到孔槽，板体待复核"
                else:
                    message = "部分铜形或钻孔落在已识别板体外，可能存在缺失轮廓，板体待复核"
    cache.review = (stamp, message)
    return message


def simulation_notes(board, side) -> list[str]:
    notes = _face(board, side)[-1]
    if board.reported_sim_profile is not None:
        return notes
    outline = outline_layer(board)
    if outline and (recovery := _jlccam_bare_panel(board, outline)):
        notes.append(f"按原始铣边恢复 {recovery[2]} 块子板、两条工艺边和 {len(recovery[1])} 处镂空；仅供预览")
        return notes
    if not outline:
        notes.append("未识别闭合板框，按图形外接框示意")
    elif (units := _artwork_units(board, outline, closed_loop_points(outline))):
        notes.append(f"识别 {len(units)} 个子板；板间锣槽按相对轮廓预览，不作为加工尺寸")
    elif _edge_rail_profiles(board,outline,closed_loop_points(outline)):
        notes.append("工艺边按开放外侧刀路及工艺孔或分板线重建，仅供仿真")
    elif _external_rails(board, outline):
        notes.append("外部工艺边按开放刀路和钻孔或铜形推断")
    elif material_mask(board) is not None:
        notes.append("拼板内部镂空按图形覆盖估算")
    elif _needs_inference(board, outline):
        notes.append("内部刀路未闭合，按外框示意")
    if (outline and not _artwork_units(board,outline,closed_loop_points(outline))
            and not _rectangular_panel_cells(outline,closed_loop_points(outline))
            and (units_open := _recover_open_unit_paths(board,outline,closed_loop_points(outline)))):
        notes.append(f"按机械线小断点与成组钻孔复原 {len(units_open)} 个子板，仅供仿真")
    recovered = _rectangular_panel_cells(outline,closed_loop_points(outline)) if outline else None
    if recovered:
        notes.append(f"根据四边机械线恢复 {recovered[2]} 个重复子板")
    if outline and (extra := _supplemental_mechanical_voids(board,outline,closed_loop_points(outline))):
        notes.append(f"从独立机械层识别 {len(extra)} 处内部镂空，仅供仿真")
    if outline is not None:
        if slots := _rail_edge_notches(board,outline,closed_loop_points(outline)):
            notes.append(f"按机械线显示 {len(slots)} 处工艺边锣槽，仅供仿真")
        if outline.sim_cache.repair:
            notes.append(outline.sim_cache.repair)
        if warning := _profile_warning(board, outline):
            notes.append(warning)
        assembly = _separate_panel_material(board, outline, closed_loop_points(outline))
        if assembly:
            notes.append(f"按机械层轮廓显示 {assembly[2]} 个子板、板间铣空和 {assembly[3]} 个连接桥")
    if any(not l.visible and l.object_count for l in board.layers):
        notes.append("已隐藏的功能图层不参与仿真，板框仍用于裁切")
    if any(l.drill_depth == "blind" and _blind_face(board, l) is None for l in board.layers):
        notes.append("有盲孔未能确认入孔面，未绘制为板面开孔")
    if not any(l.kind == DRILL and l.object_count for l in board.layers):
        notes.append("未发现机钻数据；仅显示机械层已经明确画出的镂空")
    return notes


def compose_image(board: Board, renderer: LayerRenderer, size: QSize, scale: float,
                  offset: QPointF, *, mirrored: bool, side: str, simple: bool = False,
                  cache_layers: bool = True, mask_preset: str = "green",
                  finish_preset: str = "enig") -> QImage:
    """Transparent, unrotated face. Same composition for screen and file.

    SourceAtop confines *every* ink layer to the substrate, even when a pour
    overlaps a milled pocket. DestinationOut then cuts real drills and slots.
    """
    result = _blank(size)

    def view(x, y):
        return QPointF(offset.x() + (-x if mirrored else x) * scale,
                       offset.y() - y * scale)

    def bitmap(layer):
        if cache_layers:
            image, rendered = renderer.layer_image(layer, size, scale, offset,
                                                    mirrored=mirrored, sim=True)
            return image, offset - rendered
        # PNG tiles use the geometry but never displace the interactive cache.
        image = _blank(size)
        cull = renderer._viewport_bounds(size, scale, offset, mirrored=mirrored)
        renderer.paint_image(image, renderer.geometry(layer), scale, offset,
                             cull=cull, mirrored=mirrored, min_width=0.0)
        return image, QPointF()

    def union(layers):
        if not layers:
            return None
        if len(layers) == 1:
            image, shift = bitmap(layers[0])
            if shift.isNull():
                return image
        alpha = _blank(size)
        with QPainter(alpha) as gp:
            for layer in layers:
                image, shift = bitmap(layer)
                gp.drawImage(shift, image)
        return alpha

    shape = board_path(board, view)
    if shape is None:
        bounds = material_bounds(board)
        if bounds is None:
            return result
        shape = QPainterPath()
        shape.addRect(QRectF(view(bounds.left, bounds.top),
                             view(bounds.right, bounds.bottom)).normalized())
    layers, copper, openings, silk, complete, _ = _face(board, side)
    _, mask_ink, covered_copper, silk_ink = MASK_PRESETS[mask_preset]
    _, finish_ink = FINISH_PRESETS[finish_preset]
    color = SIMPLE_BOARD if simple else mask_ink
    with QPainter(result) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        estimate = material_mask(board)
        if estimate is None:
            p.fillPath(shape, QColor(color))
        else:
            mask, (left, bottom, right, top) = estimate
            p.save()
            p.setClipPath(shape)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.translate(view(left, top))
            if mirrored:
                p.scale(-1, 1)
            p.drawImage(QRectF(0, 0, (right-left)*scale, (top-bottom)*scale),
                        tint(mask, color))
            p.restore()
        p.setCompositionMode(_MODE.CompositionMode_SourceAtop)

        def ink(items, rgb):
            for item in items:
                image, shift = bitmap(item)
                p.drawImage(shift, tint(image, rgb))

        if simple:
            rails = [l for l in layers if _named(l, "panel_rails")]
            if not rails:
                rails = [l for l in layers if Path(l.name).stem.lower().endswith(RAIL_NAME_SUFFIX)
                         and l.kind == TOP_COPPER]
            ink(rails, SIMPLE_RAIL)
            ink(silk, SIMPLE_SILK)
        else:
            cu = union(copper)
            if cu is not None:
                p.drawImage(0, 0, tint(cu, covered_copper))
            ink(silk, silk_ink)
            mask = union(openings)
            if mask is not None:
                # Keep the original ENIG illustration for legacy incomplete jobs.
                # Other finishes require known openings and actual exposed copper.
                verified = (complete and cu is not None
                            and any(l.kind in ("顶层阻焊", "底层阻焊") for l in openings))
                if finish_preset == "enig" or verified:
                    metal = tint(mask, finish_ink)
                    if complete and cu is not None:
                        p.drawImage(0, 0, tint(mask, SIM_SUBSTRATE))
                        with QPainter(metal) as gp:
                            gp.setCompositionMode(_MODE.CompositionMode_DestinationIn)
                            gp.drawImage(0, 0, cu)
                    p.drawImage(0, 0, metal)
                else:
                    p.drawImage(0, 0, tint(mask, SIM_SUBSTRATE))
            del cu, mask
        ink([l for l in layers if _named(l, "panel_vcut")],
            SIMPLE_SILK if simple else SIM_SCORE)
        ink([l for l in layers if _blind_face(board, l) == side], SIM_BLIND_RECESS)
        p.setCompositionMode(_MODE.CompositionMode_DestinationOut)
        for layer in layers:
            if _through_drill(layer) or _named(layer, "panel_route"):
                image, shift = bitmap(layer)
                p.drawImage(shift, image)
    return result


def export_png(board: Board, renderer: LayerRenderer, filename, *, side: str,
               mirrored: bool, rotation: int, long_edge: int, transparent: bool,
               mask_preset: str = "green", finish_preset: str = "enig",
               ) -> tuple[int, int]:
    """Fit the complete face and write a PNG atomically without chrome.

    Stripes have one pixel of overlap for antialiasing. Supersampling is
    bounded by tile size rather than disabled on large exports.
    """
    if not isinstance(long_edge, int) or not 256 <= long_edge <= 4096:
        raise ValueError("仿真图长边请设在 256 至 4096 像素之间。")
    bounds = material_bounds(board)
    if (bounds is None or not all(isfinite(v) and v > 1.e-8
                                  for v in (bounds.width, bounds.height))):
        raise ValueError("没有可导出的板面，请先打开有效工程。")
    margin = max(4, round(long_edge * 0.015))
    scale = (long_edge - 2*margin) / max(bounds.width, bounds.height)
    width = min(long_edge, round(bounds.width * scale) + 2*margin)
    height = min(long_edge, round(bounds.height * scale) + 2*margin)
    cx, cy = (bounds.left+bounds.right)/2, (bounds.bottom+bounds.top)/2
    ox = width/2 + (cx if mirrored else -cx) * scale
    oy = height/2 + cy * scale
    output = _blank(QSize(width, height))
    if not transparent:
        output.fill(QColor(SIM_BACKGROUND))
    with QPainter(output) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        chunk = max(32, 2_800_000 // (4*width))
        for y in range(0, height, chunk):
            h = min(chunk, height-y)
            stripe = compose_image(board, renderer, QSize(2*width, 2*(h+2)), 2*scale,
                                   QPointF(2*ox, 2*(oy-y+1)), mirrored=mirrored,
                                   side=side, cache_layers=False,
                                   mask_preset=mask_preset, finish_preset=finish_preset)
            painter.drawImage(QRectF(0, y, width, h), stripe, QRectF(0, 2, 2*width, 2*h))
            del stripe
    if rotation % 4:
        output = output.transformed(QTransform().rotate(90*(rotation % 4)))
    output.setDotsPerMeterX(round(scale * 1000))
    output.setDotsPerMeterY(round(scale * 1000))
    file = QSaveFile(str(filename))
    if not file.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    if not output.save(file, "PNG"):
        file.cancelWriting()
        raise OSError("PNG 编码失败，原文件未改动。")
    if not file.commit():
        raise OSError(file.errorString())
    return output.width(), output.height()
