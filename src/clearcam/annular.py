"""Minimum plated annular ring from a uniquely identified original copper flash.

Coordinates are board-space mm (Y up). Artwork CAD geometry only: no etch,
registration or plating allowances are fabricated from the Gerber.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import cos, hypot, isfinite, pi, radians, sin, sqrt

from .macro_export import polygon_record
from .measure import MeasuredHole, board_holes
from .model import Aperture, Board, Bounds, Draw, Flash, Layer, Point, arc_points

COPPER_KINDS = frozenset({"顶层线路", "底层线路", "内层线路"})
EPS = 1.0e-8
MATCH = 1.0e-6


@dataclass(frozen=True, slots=True)
class AnnularRingResult:
    distance: float | None
    a: Point | None
    b: Point | None
    status: str
    message: str


def _unsupported(reason: str) -> AnnularRingResult:
    return AnnularRingResult(None, None, None, "unsupported", reason)


def _add(a, b):
    return Point(a.x+b.x, a.y+b.y)


def _sub(a, b):
    return Point(a.x-b.x, a.y-b.y)


def _scale(a, amount):
    return Point(a.x*amount, a.y*amount)


def _dot(a, b):
    return a.x*b.x+a.y*b.y


def _cross(a, b):
    return a.x*b.y-a.y*b.x


def _norm(a):
    return hypot(a.x,a.y)


def _perp(a):
    return Point(-a.y,a.x)


def _unit(a, fallback=Point(1.,0.)):
    length = _norm(a)
    return _scale(a,1/length) if length>EPS else fallback


def _project(p,a,b):
    d = _sub(b,a)
    length2 = _dot(d,d)
    t = min(1.,max(0.,_dot(_sub(p,a),d)/length2)) if length2>EPS**2 else 0.
    return _add(a,_scale(d,t))


def _edges(points):
    return zip(points,points[1:]+points[:1])


@dataclass(frozen=True, slots=True)
class _Shape:
    """Convex polygon, or disk swept over a straight line."""
    points: tuple[Point,...]
    radius: float = 0.

    def bounds(self):
        return Bounds.from_points(self.points).expand(self.radius)

    def key(self):
        return (round(self.radius,9),tuple(sorted(set((round(p.x,9),round(p.y,9))
                                                      for p in self.points))))


def _signed_rim(p: Point, shape: _Shape) -> tuple[float, Point]:
    """Positive signed distance inside a convex pad, with exact rim witness."""
    if shape.radius:
        a,b = shape.points
        center = _project(p,a,b)
        v = _sub(p,center)
        outward = _unit(v,_unit(_perp(_sub(b,a))))
        return (shape.radius-_norm(v), _add(center,_scale(outward,shape.radius)))
    nearest = None
    distance = float("inf")
    inside = True
    for a,b in _edges(shape.points):
        # Polygon is counterclockwise.
        if _cross(_sub(b,a),_sub(p,a)) < -EPS*_norm(_sub(b,a)):
            inside = False
        candidate = _project(p,a,b)
        d = _norm(_sub(p,candidate))
        if d<distance:
            distance,nearest = d,candidate
    return (distance if inside else -distance),nearest


def _placed(p, x, y, angle):
    c,s=cos(angle),sin(angle)
    return Point(p.x+x*c-y*s, p.y+x*s+y*c)


def _capsule(center, radius, halfline, angle):
    return _Shape((_placed(center,-halfline,0.,angle),_placed(center,halfline,0.,angle)),radius)


def _hole_shape(hole):
    if (hole.shape not in ("circle","slot")
            or not all(isfinite(v) for v in (hole.x,hole.y,hole.minor,hole.major,hole.angle))
            or not 0.<hole.minor<=hole.major
            or (hole.shape=="circle" and abs(hole.major-hole.minor)>MATCH)):
        return None
    return _capsule(Point(hole.x,hole.y),hole.minor/2,
                    (hole.major-hole.minor)/2,hole.angle)


def _pad_shape(flash: Flash) -> _Shape | None:
    ap,p=flash.aperture,flash.center
    w,h=ap.size_x,ap.size_y_or_x
    if (ap.hole or not all(isfinite(v) for v in (p.x,p.y,w,h,ap.rotation)) or min(w,h)<=0):
        return None
    k=ap.shape.upper()
    angle=radians(ap.rotation%360)
    if k=="C" and abs(w-h)<=MATCH:
        return _capsule(p,w/2,0.,0.)
    if k in ("R","RECT"):
        return _Shape(tuple(_placed(p,x,y,angle) for x,y in
                            ((-w/2,-h/2),(w/2,-h/2),(w/2,h/2),(-w/2,h/2))))
    if k in ("O","OBROUND"):
        return _capsule(p,min(w,h)/2,abs(w-h)/2,angle+(pi/2 if h>w else 0.))
    if k=="MACRO" and polygon_record(ap):
        _,raw,rotation=ap.macro_geometry[0]
        pts=tuple(_placed(p,x,y,radians(rotation%360)) for x,y in raw[:-1])
        first=pts[0]
        if sum(_cross(_sub(a,first),_sub(b,first)) for a,b in _edges(pts))<0:
            pts=pts[::-1]
        return _Shape(pts)
    return None


@dataclass(frozen=True, slots=True)
class _Arc:
    center: Point
    radius: float
    outward: Point | None = None  # full circle if None; otherwise outward half


def _pieces(shape: _Shape):
    """Original linear or circular boundary pieces; no tessellation."""
    if not shape.radius:
        yield from _edges(shape.points)
        return
    a,b=shape.points
    if _norm(_sub(b,a))<=EPS:
        yield _Arc(a,shape.radius)
        return
    axis=_unit(_sub(b,a))
    off=_scale(_perp(axis),shape.radius)
    yield _Arc(a,shape.radius,_scale(axis,-1))
    yield _Arc(b,shape.radius,axis)
    yield (_add(a,off),_add(b,off))
    yield (_sub(a,off),_sub(b,off))


def _arc_contains(arc,p):
    return arc.outward is None or _dot(_sub(p,arc.center),arc.outward)>=-EPS


def _intersections(s,t):
    if isinstance(t,_Arc) and not isinstance(s,_Arc):
        s,t=t,s
    if isinstance(s,_Arc) and isinstance(t,_Arc):
        v=_sub(t.center,s.center)
        d=_norm(v)
        if d<=EPS:
            if abs(s.radius-t.radius)<=EPS:
                axes=(Point(1.,0.),Point(0.,1.),Point(-1.,0.),Point(0.,-1.))
                special=tuple(p for a in (s.outward,t.outward) if a is not None
                              for p in (a,_perp(a),_scale(_perp(a),-1)))
                for u in axes+special:
                    p=_add(s.center,_scale(u,s.radius))
                    if _arc_contains(s,p) and _arc_contains(t,p):
                        yield p
            return
        if d>s.radius+t.radius+EPS or d<abs(s.radius-t.radius)-EPS:
            return
        u=_scale(v,1/d)
        q=(s.radius*s.radius-t.radius*t.radius+d*d)/(2*d)
        step=sqrt(max(0.,s.radius*s.radius-q*q))
        base=_add(s.center,_scale(u,q))
        for h in (-step,step):
            p=_add(base,_scale(_perp(u),h))
            if _arc_contains(s,p) and _arc_contains(t,p):
                yield p
        return
    if isinstance(s,_Arc):
        a,b=t
        v=_sub(b,a)
        length=_norm(v)
        if length<=EPS:
            return
        u=_scale(v,1/length)
        delta=_sub(s.center,a)
        center_s=_dot(delta,u)
        perpendicular=abs(_cross(u,delta))
        if perpendicular>s.radius+EPS:
            return
        step=sqrt(max(0.,s.radius*s.radius-perpendicular*perpendicular))
        for along in (center_s-step,center_s+step):
            if -EPS<=along<=length+EPS:
                p=_add(a,_scale(u,along))
                if _arc_contains(s,p):
                    yield p
        return
    a,b=s
    c,d=t
    u,v=_sub(b,a),_sub(d,c)
    scale=_norm(u)*_norm(v)
    det=_cross(u,v)
    if abs(det)<=EPS*scale:
        for p,x,y in ((a,c,d),(b,c,d),(c,a,b),(d,a,b)):
            if _norm(_sub(p,_project(p,x,y)))<=EPS:
                yield p
    else:
        q=_sub(c,a)
        k,j=_cross(q,v)/det,_cross(q,u)/det
        if -EPS<=k<=1.+EPS and -EPS<=j<=1.+EPS:
            yield _add(a,_scale(u,k))


def _fatal_warning(layer) -> bool:
    return any(not w.startswith("已忽略") for w in layer.warnings)


def _same_center(a,b):
    return abs(a.x-b.x)<=MATCH and abs(a.y-b.y)<=MATCH


def _same_hole(a,b):
    if a.shape!=b.shape or not _same_center(a,b) or (
            abs(a.minor-b.minor)>MATCH or abs(a.major-b.major)>MATCH):
        return False
    return a.shape=="circle" or abs(sin(a.angle-b.angle))*a.major<=MATCH


def _verify_drill(board, hole, copper):
    """Find the actual source hit and refuse duplicates or unclear plating."""
    peers=[]
    for layer in board.layers:
        if layer.kind=="钻孔" and not layer.negative:
            peers.extend((layer,other) for other in board_holes(Board(layers=[layer]))
                         if _same_center(hole,other))
    if len(peers)!=1 or not _same_hole(hole,peers[0][1]):
        return "未能唯一确认该钻孔的原始记录，孔环待复核"
    drill,verified=peers[0]
    if drill.drill_plated is False:
        return "该孔标为非镀通孔（NPTH），不计算孔环"
    if (drill.drill_plated is not True or drill.drill_depth!="through"
            or drill.drill_span is None or _fatal_warning(drill)):
        return "钻孔未明确标注镀通孔及通孔层跨度，孔环待复核"
    start,end=drill.drill_span
    if start!=1 or end<=start:
        return "镀通孔层跨度异常，孔环待复核"
    bottoms={layer.copper_level for layer in board.layers
             if layer.kind=="底层线路" and layer.copper_level is not None}
    if bottoms and bottoms!={end}:
        return "钻孔层跨度与铜叠层不符，孔环待复核"
    level=copper.copper_level
    if ((copper.kind=="顶层线路" and level not in (None,start))
            or (copper.kind=="底层线路" and level not in (None,end))
            or (copper.kind=="内层线路" and (level is None or not start<level<end))):
        return "所选铜层不在已确认的钻孔层跨度内，孔环待复核"
    return ""


def _ap_extent(ap: Aperture):
    """Conservative radius: used only to rule out far-off exposures."""
    w,h=ap.size_x,ap.size_y_or_x
    if not all(isfinite(v) and v>0 for v in (w,h)):
        return None
    if ap.shape.upper()=="MACRO" and not ap.macro_geometry:
        return None
    return hypot(w,h)/2


def _exposure_bounds(obj):
    if isinstance(obj,Flash):
        center=obj.center
        radius=_ap_extent(obj.aperture)
        return None if radius is None else Bounds(center.x,center.y,center.x,center.y).expand(radius)
    if isinstance(obj,Draw):
        radius=_ap_extent(obj.aperture)
        if radius is None:
            return None
        if not obj.arc:
            return Bounds.from_points((obj.start,obj.end)).expand(radius)
        if obj.center is None:
            return None
        # Bounding the full circle is conservative and independent of tessellation.
        cc=obj.center
        rr=radius+max(_norm(_sub(obj.start,cc)),_norm(_sub(obj.end,cc)))
        return Bounds(cc.x-rr,cc.y-rr,cc.x+rr,cc.y+rr)
    return Bounds.from_points(p for path in obj.contours for p in path)


def _touch(a,b):
    return a is None or (a.left<=b.right+EPS and a.right>=b.left-EPS
                         and a.bottom<=b.top+EPS and a.top>=b.bottom-EPS)


def _cleared_locally(layer, index, bounds):
    groups=(layer.draws,layer.flashes,layer.regions)
    # An earlier clear can be safely repainted by this D03 only when the
    # sequence is known. Unknown order is handled conservatively.
    try:
        order=layer.verified_paint_order()
    except ValueError:
        return True
    if order is None:
        return any(obj.polarity!="D" and _touch(_exposure_bounds(obj),bounds)
                   for group in groups for obj in group)
    counters=[0,0,0]
    started=False
    for kind in order:
        j=counters[kind]
        obj=groups[kind][j]
        counters[kind]+=1
        if kind==1 and j==index:
            started=True
        elif started and obj.polarity!="D" and _touch(_exposure_bounds(obj),bounds):
            return True
    return False


def measure_annular_ring(board: Board, hole: MeasuredHole, copper_layer: Layer) -> AnnularRingResult:
    """Measure the narrowest remaining margin of the original copper pad."""
    shape=_hole_shape(hole) if hole is not None else None
    if shape is None:
        return _unsupported("仅支持圆孔与单段直槽孔，复杂孔的孔环待复核")
    if (copper_layer is None or not any(l is copper_layer for l in board.layers)
            or copper_layer.kind not in COPPER_KINDS or copper_layer.negative):
        return _unsupported("请先选一个正片铜层，再量镀通孔的孔环")
    if _fatal_warning(copper_layer):
        return _unsupported("当前铜层有未确认的解析信息，孔环待复核")
    if reason:=_verify_drill(board,hole,copper_layer):
        return _unsupported(reason)
    center=Point(hole.x,hole.y)
    candidates={}
    for index,f in enumerate(copper_layer.flashes):
        if f.polarity!="D":
            continue
        delta=_norm(_sub(center,f.center))
        radius=_ap_extent(f.aperture)
        if radius is None:
            return _unsupported("当前铜层含无法核实范围的焊盘光圈，孔环待复核")
        if delta>radius+EPS:
            continue
        pad=_pad_shape(f)
        if pad is None:
            return _unsupported("孔附近有未支持的焊盘光圈，孔环待复核")
        if _signed_rim(center,pad)[0]>=-EPS:
            # Identical repeats aren't distinct pads; later D03 defines which
            # overlapping LPC operations can still affect this flash.
            candidates[pad.key()]=(index,pad)
    if len(candidates)!=1:
        return _unsupported("所选铜层没有唯一可识别的原始焊盘，不用走线或铜皮代算")
    (index,pad),=candidates.values()
    if _cleared_locally(copper_layer,index,pad.bounds()):
        return _unsupported("该焊盘附近有清铜或光绘顺序不明，实际铜边待复核")

    # Distance to the boundary of a convex pad is concave inside the pad;
    # the narrowest clearance from a straight capsule occurs at an axis end.
    candidates=[(margin,p,b) for p in shape.points for margin,b in (_signed_rim(p,pad),)]
    margin,p,b=min(candidates,key=lambda row:row[0])
    gap=margin-shape.radius
    if gap>EPS:
        a=_add(p,_scale(_unit(_sub(b,p)),shape.radius))
        return AnnularRingResult(gap,a,b,"ok","原始焊盘外缘到钻孔边的最小孔环")

    # Return a coincident point when the exact boundaries cross or touch.
    for s in _pieces(shape):
        for t in _pieces(pad):
            for pt in _intersections(s,t):
                return AnnularRingResult(0.,pt,pt,"breakout","孔边已触及或越过焊盘外缘，孔环为 0")
    # A larger bore can swallow the entire source pad without an intersection.
    _,a=_signed_rim(b,shape)
    return AnnularRingResult(0.,a,b,"breakout","钻孔覆盖原始焊盘，孔环为 0")

