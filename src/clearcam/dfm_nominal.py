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


def _segments(draw):
    a = draw.start.x, draw.start.y
    b = draw.end.x, draw.end.y
    if not all(map(math.isfinite, (*a,*b))):
        raise ValueError
    if not draw.arc:
        return [a,b]
    c = draw.center
    if c is None:
        raise ValueError
    radius = math.hypot(a[0]-c.x,a[1]-c.y)
    if not 0 < radius < 100000 or abs(radius-math.hypot(b[0]-c.x,b[1]-c.y)) > ARC_ERROR:
        raise ValueError
    start = math.atan2(a[1]-c.y,a[0]-c.x)
    finish = math.atan2(b[1]-c.y,b[0]-c.x)
    sign = -1 if draw.clockwise else 1
    span = (sign*(finish-start)) % math.tau
    if span < 1e-9:
        span = math.tau
    step = min(math.pi/8, 2*math.acos(max(-1.,1-ARC_ERROR/radius)))
    n = math.ceil(span/step)
    if n > 1800:
        raise ValueError
    return [a]+[(c.x+radius*math.cos(start+sign*span*i/n),
                  c.y+radius*math.sin(start+sign*span*i/n)) for i in range(1,n)]+[b]


def nominal_contours(board):
    layers = [l for l in board.layers if l.kind=="板框"]
    explicit = [l for l in layers if l.file_function[:1]==("profile",)]
    selected = explicit or layers
    if len(selected)!=1:
        return None
    l=selected[0]
    if l.negative or serious_warnings(l) or l.flashes or l.regions or not 1<=len(l.draws)<=400:
        return None
    try:
        parts=[_segments(d) for d in l.draws if d.polarity=="D"]
    except (ValueError, ArithmeticError):
        return None
    if len(parts)!=len(l.draws) or sum(map(len,parts))>2200:
        return None
    def key(p):
        return round(p[0],5), round(p[1],5)
    graph=defaultdict(list)
    for i,seg in enumerate(parts):
        graph[key(seg[0])].append(i)
        graph[key(seg[-1])].append(i)
    # Legacy outlines can have tiny plotting gaps. Only show nominal numbers when
    # every loose endpoint has one unambiguous partner; never change source CAM.
    joins = []
    if any(len(ids)!=2 for ids in graph.values()):
        if any(len(ids)>2 for ids in graph.values()):
            return None
        ends = [k for k,ids in graph.items() if len(ids)==1]
        if not ends or len(ends)>40:
            return None
        pairs = {a:[b for b in ends if a!=b and math.dist(a,b)<=.030] for a in ends}
        if any(len(bs)!=1 for bs in pairs.values()):
            return None
        original = {key(q):q for seg in parts for q in (seg[0],seg[-1])}
        for a,bs in pairs.items():
            b=bs[0]
            if a>b:
                continue
            joins.append(math.dist(original[a],original[b]))
            i=len(parts)
            parts.append([original[a],original[b]])
            graph[a].append(i)
            graph[b].append(i)
    used=set()
    loops=[]
    for i,path in enumerate(parts):
        if i in used:
            continue
        used.add(i)
        loop=path.copy()
        start=key(loop[0])
        while key(loop[-1])!=start:
            next_id=next((v for v in graph[key(loop[-1])] if v not in used),None)
            if next_id is None:
                return None
            seg=parts[next_id]
            if key(seg[0])!=key(loop[-1]):
                seg=seg[::-1]
            loop.extend(seg[1:])
            used.add(next_id)
        if len(loop)<4:
            return None
        loop[-1]=loop[0]
        loops.append(loop)
    edges=[]
    for lid, loop in enumerate(loops):
        for i,(a,b) in enumerate(zip(loop,loop[1:])):
            if math.dist(a,b)<=1e-8:
                return None
            edges.append((a,b,lid,i,len(loop)-1))
    # Self-intersections, touching cutouts and overlapping contours are not reliable profiles.
    order=sorted(edges,key=lambda e:min(e[0][0],e[1][0]))
    for i,(a,b,lid,k,n) in enumerate(order):
        for j in range(i+1,len(order)):
            c,d,lid2,k2,_=order[j]
            if min(c[0],d[0])>max(a[0],b[0])+1e-7:
                break
            if lid==lid2 and ((k-k2)%n in (1,n-1)):
                continue
            if min(c[1],d[1])>max(a[1],b[1])+1e-7 or min(a[1],b[1])>max(c[1],d[1])+1e-7:
                continue
            x,y=segment_segment_closest(a,b,c,d)
            if math.dist(x,y)<1e-7:
                return None
    return loops, [(a,b) for a,b,*_ in edges], (len(joins),max(joins,default=0.0))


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


def copper_edge_measurement(outline, copper, cache=None):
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
    indexes = []
    for layer in copper:
        original = layer
        if layer.warnings and not serious_warnings(layer):
            layer = replace(layer, warnings=[])
        index = cache.get(id(layer)) if cache is not None else None
        if index is None:
            index = build_copper(layer)
            if cache is not None and original is layer:
                cache[id(layer)] = index
        if index.error:
            return None, index.error
        indexes.append((layer.name, index))
    return edge_minimum(outline, indexes)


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
