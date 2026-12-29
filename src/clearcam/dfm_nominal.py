"""Conservative nominal geometry fallback. No fabrication pass/fail."""
from collections import defaultdict
from dataclasses import replace
import math
import re

from .measure import point_segment_closest, segment_segment_closest
from .clearance import _axis
from .model import Point

ARC_ERROR = .005
_REPORT = re.compile(r"已忽略\s*\d+\s*个无图元文件[：:]\s*Status Report\.Txt\s*$", re.I)


def serious_warnings(layer):
    return [w for w in layer.warnings if not _REPORT.fullmatch(str(w))]


def nominal_drill(drills):
    # A single imported file can be measured in 2D without guessing its plating or Z depth.
    if len(drills) != 1:
        return None
    layer = drills[0]
    if serious_warnings(layer) or layer.drill_depth in ("blind", "buried") or layer.drill_span is not None:
        return None
    return replace(layer, warnings=[], drill_depth="through")


def _segments(draw, error=ARC_ERROR, budget=1800):
    a = draw.start.x, draw.start.y
    b = draw.end.x, draw.end.y
    if type(draw.arc) is not bool or not all(map(math.isfinite, (*a,*b))):
        raise ValueError("走线坐标或插值无效")
    if not draw.arc:
        if draw.center is not None:
            raise ValueError("直线含圆心")
        return [a,b]
    c = draw.center
    if c is None or not all(map(math.isfinite, (c.x, c.y))) or type(draw.clockwise) is not bool:
        raise ValueError("圆弧参数无效")
    radius = math.hypot(a[0]-c.x,a[1]-c.y)
    mismatch = abs(radius-math.hypot(b[0]-c.x,b[1]-c.y))
    if not 0 < radius < 100000 or mismatch > min(error/2, radius*5e-3):
        raise ValueError("圆弧半径不一致")
    start = math.atan2(a[1]-c.y,a[0]-c.x)
    finish = math.atan2(b[1]-c.y,b[0]-c.x)
    sign = -1 if draw.clockwise else 1
    span = (sign*(finish-start)) % math.tau
    if a == b:
        span = math.tau
    elif min(span, math.tau-span) < 1e-12:
        raise ValueError("圆弧方向不明确")
    # Reserve part of the sagitta budget for endpoint rounding.
    step = min(math.pi/8, 2*math.acos(max(-1.,1-(error-mismatch)/radius)))
    n = math.ceil(span/step)
    if n > budget:
        raise ValueError("圆弧离散超出预算")
    return [a]+[(c.x+radius*math.cos(start+sign*span*i/n),
                  c.y+radius*math.sin(start+sign*span*i/n)) for i in range(1,n)]+[b]


def nominal_contours(board, *, diagnostics=None):
    layers = [l for l in board.layers if l.kind=="板框"]
    explicit = [l for l in layers if l.file_function[:1]==("profile",)]
    selected = [board.confirmed_dfm_profile] if board.confirmed_dfm_profile is not None else explicit or layers
    if len(selected)!=1:
        return None
    l=selected[0]
    if (l.negative or l.file_polarity not in ("", "positive") or serious_warnings(l)
            or l.flashes or l.regions or not 1<=len(l.draws)<=400):
        return None
    parts = []
    errors = []
    seen = set()
    try:
        l.verified_paint_order()
        for d in l.draws:
            if d.polarity != "D":
                return None
            seg = _segments(d)
            a, b = seg[0], seg[-1]
            if a == b:
                if not d.arc:
                    return None
                token = ("circle", d.center, math.dist(a, (d.center.x, d.center.y)))
            else:
                # Reverse traversal of the same arc also reverses its direction.
                token = (min(a,b), max(a,b), d.center, d.arc and (d.clockwise ^ (a>b)))
            if token not in seen:
                seen.add(token)
                parts.append(seg)
                # The angular cap also bounds sagitta on very small circles.
                if d.arc:
                    center = (d.center.x, d.center.y)
                    r = math.dist(a, center)
                    errors.append(min(ARC_ERROR, r*(1-math.cos(math.pi/16))
                                      + abs(r-math.dist(b, center))))
                else:
                    errors.append(0.)
    except (ValueError, ArithmeticError, TypeError, AttributeError):
        return None
    if sum(map(len,parts))>2200:
        return None
    graph=defaultdict(list)
    for i,seg in enumerate(parts):
        graph[seg[0]].append(i)
        graph[seg[-1]].append(i)
    # Legacy outlines can have tiny plotting gaps. Only show nominal numbers when
    # every loose endpoint has one unambiguous partner; never change source CAM.
    joins = []
    gap_details = []
    if any(len(ids)!=2 for ids in graph.values()):
        if any(len(ids)>2 for ids in graph.values()):
            return None
        ends = [k for k,ids in graph.items() if len(ids)==1]
        if not ends or len(ends)>40:
            return None
        pairs = {a:[b for b in ends if a!=b and math.dist(a,b)<=.030] for a in ends}
        if any(len(bs)!=1 for bs in pairs.values()):
            return None
        # Join only mutual unique endpoints. Snap to midpoint in the *nominal*
        # calculation, replacing an artificial backtracking connector with a
        # bounded endpoint displacement. Never alter source CAM or claim exactness.
        snaps={}
        for a,bs in pairs.items():
            b=bs[0]
            if a>b:continue
            distance=math.dist(a,b)
            joins.append(distance)
            gap_details.append((a,b,distance))
            mid=((a[0]+b[0])/2,(a[1]+b[1])/2)
            snaps[a]=snaps[b]=mid
        graph=defaultdict(list)
        for i,seg in enumerate(parts):
            for j in (0,-1):
                point=seg[j]
                if point in snaps:
                    seg[j]=snaps[point]
                    errors[i]+=math.dist(point,seg[j])
            graph[seg[0]].append(i)
            graph[seg[-1]].append(i)
        if any(len(ids)!=2 for ids in graph.values()):return None
    used=set()
    loops=[]
    edges=[]
    for i,path in enumerate(parts):
        if i in used:
            continue
        used.add(i)
        loop=path.copy()
        tolerances = [errors[i]] * (len(path)-1)
        while loop[-1] != loop[0]:
            next_id=next((v for v in graph[loop[-1]] if v not in used),None)
            if next_id is None:
                return None
            seg=parts[next_id]
            if seg[0] != loop[-1]:
                seg=seg[::-1]
            loop.extend(seg[1:])
            tolerances.extend([errors[next_id]] * (len(seg)-1))
            used.add(next_id)
        if len(loop)<4:
            return None
        # Adjacent edges are skipped by the intersection scan below.
        for k,(b,c) in enumerate(zip(loop,loop[1:])):
            a = loop[k-1] if k else loop[-2]
            if math.dist(b,c)<=1e-8:
                return None
            if math.dist(c, point_segment_closest(c,a,b)) < 1e-8 or (
                    math.dist(a, point_segment_closest(a,b,c)) < 1e-8):
                return None
            edges.append((b,c,len(loops),k,len(loop)-1,tolerances[k]))
        loops.append(loop)
    # Self-intersections, touching cutouts and overlapping contours are not reliable profiles.
    order=sorted(edges,key=lambda e:min(e[0][0],e[1][0]))
    max_error=max((e[-1] for e in edges),default=ARC_ERROR)
    for i,(a,b,lid,k,n,error) in enumerate(order):
        for j in range(i+1,len(order)):
            c,d,lid2,k2,_,other_error=order[j]
            if min(c[0],d[0])>max(a[0],b[0])+error+max_error+1e-7:
                break
            if lid==lid2 and ((k-k2)%n in (1,n-1)):
                continue
            tolerance = error + other_error + 1e-7
            if min(c[1],d[1])>max(a[1],b[1])+tolerance or min(a[1],b[1])>max(c[1],d[1])+tolerance:
                continue
            x,y=segment_segment_closest(a,b,c,d)
            if math.dist(x,y)<=tolerance:
                return None
    if diagnostics is not None: diagnostics["gaps"]=tuple(gap_details)
    return loops, [(a,b) for a,b,*_ in edges], (len(joins),max(joins,default=0.0))



def nominal_public_contours(board):
    """Public nominal screening only; never alter production/assembly geometry."""
    plain = nominal_contours(board)
    if plain is not None:
        return plain, ""
    # Never override an explicit engineer selection, a preview-only board or an
    # ambiguous profile. Original private guards stay in nominal_contours.
    if board.confirmed_dfm_profile is not None or board.preview_only_reason:
        return None, ""
    candidates = [l for l in board.layers if l.kind == "板框"
                  and l.file_function[:1] == ("profile",)]
    if len(candidates) != 1:
        return None, ""
    layer = candidates[0]
    if (layer.negative or layer.file_polarity not in ("", "positive")
            or serious_warnings(layer) or layer.flashes
            or not 1 <= len(layer.regions) <= 16
            or not 1 <= len(layer.draws) <= 400):
        return None, ""
    try:
        from shapely.geometry import Polygon, LineString
        from shapely.ops import unary_union
        from shapely.errors import GEOSException
    except ImportError:
        return None, ""
    try:
        if any(d.polarity != "D" or not d.aperture.is_round
               or d.aperture.hole != 0 or d.aperture.macro_name
               or d.aperture.macro_geometry or d.aperture.macro_parameters
               or not math.isfinite(d.aperture.size_x)
               or d.aperture.size_x <= 0
               or d.aperture.size_x != d.aperture.size_y_or_x
               for d in layer.draws):
            return None, ""
        layer.verified_paint_order()
        stroke = replace(layer, regions=[], native_paint_order=None)
        clone = replace(board, layers=[stroke if l is layer else l for l in board.layers])
        result = nominal_contours(clone)
        if result is None:
            return None, ""
        polygons = [Polygon(loop) for loop in result[0]]
        if any(not p.is_valid or p.is_empty or p.area <= 0 for p in polygons):
            return None, ""
        # A duplicated outline must be covered by original straight strokes.
        # A virtual gap or tessellated circular approximation is not proof.
        native_straights = unary_union([
            LineString([(d.start.x, d.start.y), (d.end.x, d.end.y)])
            for d in layer.draws if not d.arc
        ])
        matched = set()
        for region in layer.regions:
            if region.polarity != "D" or len(region.contours) != 1:
                return None, ""
            contour = [(p.x, p.y) for p in region.contours[0]]
            if (not 4 <= len(contour) <= 2200 or contour[0] != contour[-1]
                    or not all(math.isfinite(v) for p in contour for v in p)):
                return None, ""
            polygon = Polygon(contour)
            if (not polygon.is_valid or polygon.is_empty or polygon.area <= 0
                    or any(a == b for a, b in zip(contour, contour[1:]))):
                return None, ""
            hits = [i for i, p in enumerate(polygons)
                    if p.boundary.equals(polygon.boundary)]
            if (len(hits) != 1 or hits[0] in matched
                    or not native_straights.covers(polygon.boundary)):
                return None, ""
            matched.add(hits[0])
        return result, (f"已核对 {len(matched)} 个 G36 区域与原始直线笔划闭环完全重合；"
                        "仅用于名义净距，原始 CAM 未修改。")
    except (ValueError, TypeError, ArithmeticError, AttributeError, GEOSException):
        return None, ""


def _inside(p, edges):
    x,y=p
    hits=0
    for (a,b),(c,d) in edges:
        if (b>y)!=(d>y) and x < (c-a)*(y-b)/(d-b)+a:
            hits+=1
    return bool(hits%2)


def _legacy_capsules(copper):
    """Dependency-free compatibility for fully supported positive layers only."""
    for layer in copper:
        layer.verified_paint_order()
        if layer.negative or layer.file_polarity not in ("", "positive") or serious_warnings(layer) or layer.regions:
            raise ValueError
        for item in (*layer.flashes, *layer.draws):
            ap = item.aperture
            w, h = ap.size_x, ap.size_y_or_x
            if (item.polarity != "D" or ap.hole or ap.macro_name or ap.macro_geometry
                    or ap.macro_parameters or not all(map(math.isfinite, (w,h,ap.rotation)))
                    or min(w,h) <= 0):
                raise ValueError
        for f in layer.flashes:
            ap = f.aperture
            x, y = f.center.x, f.center.y
            w, h = ap.size_x, ap.size_y_or_x
            if not all(map(math.isfinite, (x,y))):
                raise ValueError
            if ap.shape == "C" and w == h:
                yield layer.name, f.center, (x,y), (x,y), w/2
            elif ap.shape in ("O", "OBROUND"):
                angle = math.radians(ap.rotation) + (math.pi/2 if h>w else 0)
                half = abs(w-h)/2
                dx, dy = half*math.cos(angle), half*math.sin(angle)
                yield layer.name, f.center, (x-dx,y-dy), (x+dx,y+dy), min(w,h)/2
            else:
                raise ValueError
        for d in layer.draws:
            ap = d.aperture
            a, b = (d.start.x,d.start.y), (d.end.x,d.end.y)
            if (d.arc or d.center is not None or ap.shape != "C" or ap.size_y_or_x != ap.size_x
                    or not all(map(math.isfinite, (*a,*b)))):
                raise ValueError
            yield layer.name, Point((a[0]+b[0])/2,(a[1]+b[1])/2), a, b, ap.size_x/2


def copper_edge_measurement(outline, copper, cache=None, *, nominal_certified_macros=False):
    """Return the legacy nominal row plus a coverage or review message."""
    try:
        from .copper import build_copper, edge_minimum
    except ImportError:
        try:
            row = _capsule_minimum(outline, list(_legacy_capsules(copper)))
        except (ValueError, ArithmeticError):
            row = None
        if row:
            return row, f"未加载 Shapely，按原解析方法测量 {row[3]} 个正片铜图元。"
        return None, "缺少可用的 Shapely 2.x，无法完整测量铜层"
    # Never read/write the strict cache from a public-only fallback.
    if nominal_certified_macros:
        cache = None
    indexes = []
    for layer in copper:
        original = layer
        if layer.warnings and not serious_warnings(layer):
            layer = replace(layer, warnings=[])
        index = cache.get(id(layer)) if cache is not None else None
        if index is None:
            index = build_copper(layer, nominal_certified_macros=True) if nominal_certified_macros else build_copper(layer)
            if cache is not None and original is layer:
                cache[id(layer)] = index
        if index.error:
            return None, index.error
        indexes.append((layer.name, index))
    row, note = edge_minimum(outline, indexes)
    if row is not None and nominal_certified_macros:
        rounded = sum(index.nominal_roundrects for _, index in indexes)
        outlines = sum(index.nominal_outlines for _, index in indexes)
        kinds = []
        if rounded: kinds.append(f"{rounded} 个圆角矩形参数宏")
        if outlines: kinds.append(f"{outlines} 个旋转轮廓参数宏（仅清理零长度重复点）")
        if kinds: note += "已按原始宏语法核验 " + "、".join(kinds) + "；仅用于名义测量。"
    return row, note


def nominal_edge_rows(outline, holes, copper, mode):
    features=[]
    if mode=="hole":
        features=[(b.layer, b.hole, *_axis(b.hole), b.hole.minor/2) for b in holes]
    elif mode=="copper":
        return copper_edge_measurement(outline, copper)[0]
    return _capsule_minimum(outline, features)


def _capsule_minimum(outline, features):
    _, edges, explicit = outline
    if not features or len(features)*len(edges)>650000:
        return None
    best=None
    for layer,pt,a,b,r in features:
        if a==b:
            dist=min(math.dist(a,point_segment_closest(a,c,d)) for c,d in edges)
        else:
            dist=min(math.dist(*segment_segment_closest(a,b,c,d)) for c,d in edges)
        delta=(dist if _inside(a,edges) and _inside(b,edges) else -dist)-r
        # Nominal only: no threshold is judged here.
        if best is None or delta<best[0]:
            best=(delta,layer,pt,len(features),explicit)
    return best
