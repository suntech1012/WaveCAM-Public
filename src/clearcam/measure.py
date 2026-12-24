"""Deterministic measurement: point-to-point, edge-to-edge and hole (mm).

Pure computational geometry, no AI, no third-party libs. Strokes (draws) are
measured centreline-to-centreline minus half the sum of the real aperture
widths; fills (flashes/regions) use their exact boundary polygons. Arcs are
tessellated at 2 degrees (sub-µm chord error at typical radii). Holes report
the drill tool's own diameter and centre-to-centre pitch.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, pi, radians, sin, sqrt

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPainterPath

from .render import LayerGeometry, _Fill, _Stroke

EPS = 1e-12


def _sub(p: tuple, q: tuple) -> tuple:
    return (p[0] - q[0], p[1] - q[1])


def _dot(p: tuple, q: tuple) -> float:
    return p[0] * q[0] + p[1] * q[1]


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


def point_segment_closest(p: tuple, a: tuple, b: tuple) -> tuple:
    ab = _sub(b, a)
    denom = _dot(ab, ab)
    t = _clamp01(_dot(_sub(p, a), ab) / denom) if denom > EPS else 0.0
    return (a[0] + ab[0] * t, a[1] + ab[1] * t)


def segment_segment_closest(p1: tuple, q1: tuple, p2: tuple, q2: tuple) -> tuple:
    """Closest points between two segments (Ericson, Real-Time Collision Detection)."""
    d1, d2, r = _sub(q1, p1), _sub(q2, p2), _sub(p1, p2)
    a, e, f = _dot(d1, d1), _dot(d2, d2), _dot(d2, r)
    if a <= EPS and e <= EPS:
        return p1, p2
    if a <= EPS:
        s, t = 0.0, _clamp01(f / e)
    elif e <= EPS:
        t, s = 0.0, _clamp01(-_dot(d1, r) / a)
    else:
        b, c = _dot(d1, d2), _dot(d1, r)
        denom = a * e - b * b
        s = _clamp01((b * f - c * e) / denom) if denom > EPS else 0.0
        t = (b * s + f) / e
        if t < 0.0:
            t, s = 0.0, _clamp01(-c / a)
        elif t > 1.0:
            t, s = 1.0, _clamp01((b - c) / a)
    return ((p1[0] + d1[0] * s, p1[1] + d1[1] * s),
            (p2[0] + d2[0] * t, p2[1] + d2[1] * t))


def stroke_polyline(path: QPainterPath) -> list[tuple]:
    """Draw paths are pure moveTo/lineTo (arcs pre-tessellated)."""
    points = []
    for index in range(path.elementCount()):
        element = path.elementAt(index)
        points.append((element.x, element.y))
    return points


def fill_polygons(path: QPainterPath) -> list[list[tuple]]:
    return [[(p.x(), p.y()) for p in polygon] for polygon in path.toSubpathPolygons()]


def _polyline_closest(points: list[tuple], other: list[tuple]) -> tuple:
    best = (float("inf"), None, None)
    for i in range(len(points) - 1):
        for j in range(len(other) - 1):
            c1, c2 = segment_segment_closest(points[i], points[i + 1], other[j], other[j + 1])
            d = hypot(c1[0] - c2[0], c1[1] - c2[1])
            if d < best[0]:
                best = (d, c1, c2)
    return best


def _point_polyline_closest(p: tuple, points: list[tuple]) -> tuple:
    best = (float("inf"), None)
    for i in range(len(points) - 1):
        c = point_segment_closest(p, points[i], points[i + 1])
        d = hypot(p[0] - c[0], p[1] - c[1])
        if d < best[0]:
            best = (d, c)
    return best


def _point_in_polygon(p: tuple, polygon: list[tuple]) -> bool:
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > p[1]) != (yj > p[1]) and p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _item_geometry(item) -> tuple:
    """(kind, polylines, half_width) for one render item."""
    if isinstance(item, _Stroke):
        return "stroke", [stroke_polyline(item.path)], item.pen_key[1] / 2
    polygons = fill_polygons(item.path)
    return "fill", polygons, 0.0


def item_distance(item_a, item_b) -> tuple:
    """Edge-to-edge distance and the closest boundary point pair (board mm).

    Negative means the copper overlaps. Strokes are compensated by their real
    aperture half-widths; fills use exact boundaries.
    """
    kind_a, lines_a, half_a = _item_geometry(item_a)
    kind_b, lines_b, half_b = _item_geometry(item_b)
    best = (float("inf"), None, None)
    for la in lines_a:
        for lb in lines_b:
            d, c1, c2 = _polyline_closest(la, lb)
            if d < best[0]:
                best = (d, c1, c2)
    d, c1, c2 = best
    return d - half_a - half_b, c1, c2


def point_item_distance(p: tuple, item) -> tuple:
    """Signed distance from a point to the item's copper edge (0 inside a fill)."""
    kind, lines, half = _item_geometry(item)
    if kind == "fill":
        for polygon in lines:
            if _point_in_polygon(p, polygon):
                return 0.0, p
    best = (float("inf"), None)
    for la in lines:
        d, c = _point_polyline_closest(p, la)
        if d < best[0]:
            best = (d, c)
    return best[0] - half, best[1]


def pick_item(geom: LayerGeometry, p: tuple, radius: float):
    """Nearest copper item within radius (board mm); returns (item, distance)."""
    from .model import Bounds
    rect = Bounds(p[0] - radius, p[1] - radius, p[0] + radius, p[1] + radius)
    order = geom.visible_items(rect)
    indices = range(len(geom.items)) if order is None else order
    best = None
    for uid in indices:
        item = geom.items[uid]
        b = item.bounds
        if b.right < rect.left or b.left > rect.right or b.top < rect.bottom or b.bottom > rect.top:
            continue
        d, _ = point_item_distance(p, item)
        score = abs(d)
        if score <= radius and (best is None or score < best[1]):
            best = (item, score)
    return best


DRILL_KIND = "钻孔"


@dataclass(frozen=True, slots=True)
class MeasuredHole:
    x: float
    y: float
    major: float
    minor: float
    angle: float = 0.0  # rad, board space, major axis
    shape: str = "circle"  # circle, slot, ellipse

    @property
    def center(self):
        return self.x,self.y

    @property
    def label(self):
        if self.shape == "circle":
            return f"孔径 Ø{self.minor:.3f} mm"
        name = "槽孔" if self.shape == "slot" else "椭圆孔"
        return f"{name} {self.major:.3f} × {self.minor:.3f} mm"

    def _axes(self,x,y):
        c,s=cos(self.angle),sin(self.angle)
        return c*x+s*y,-s*x+c*y

    def picker_gap(self,p):
        u,v=self._axes(p[0]-self.x,p[1]-self.y)
        radius=self.minor/2
        half=self.major/2
        if self.shape=="ellipse":
            # The nearest point on an ellipse to a point outside it is
            # unique and may be solved in the first quadrant by bisection.
            u,v=abs(u),abs(v)
            if (u/half)**2+(v/radius)**2<=1:
                return -radius
            a,b=half*half,radius*radius
            lo,hi=0.,max(half,radius)*hypot(u,v)
            for _ in range(34):
                m=(lo+hi)/2
                if (half*u/(a+m))**2+(radius*v/(b+m))**2>1:
                    lo=m
                else:
                    hi=m
            return hypot(u*hi/(a+hi),v*hi/(b+hi))
        # Includes circular holes as a zero-length capsule.
        c=half-radius
        return hypot(max(0.,abs(u)-c),v)-radius

    def along(self,ux,uy):
        u,v=self._axes(ux,uy)
        r,a=self.minor/2,self.major/2
        if self.shape=="ellipse":
            return 1/hypot(u/a,v/r)
        c=a-r
        if abs(v)>EPS and r*abs(u/v)<=c:
            return r/abs(v)
        return c*abs(u)+sqrt(max(0.,r*r-(c*v)**2))


def board_holes(board):
    """Only declared drill layers. Do not turn arbitrary routed contours into holes."""
    def key(p):
        return round(p.x,6),round(p.y,6)
    for layer in board.layers:
        if layer.kind!=DRILL_KIND or layer.negative:
            continue
        for f in layer.flashes:
            a=f.aperture
            code=a.shape.upper()
            if f.polarity!="D" or a.macro_geometry or a.hole:
                continue
            x,y=a.size_x,a.size_y_or_x
            if not all(isfinite(v) for v in (x,y,a.rotation)) or min(x,y)<=0:
                continue
            if code=="C":
                yield MeasuredHole(f.center.x,f.center.y,x,x)
            elif code in {"O","OBROUND","ELLIPSE","OVAL","E"}:
                long,short=max(x,y),min(x,y)
                angle=radians(a.rotation)+(pi/2 if y>x else 0.)
                shape="slot" if code in {"O","OBROUND"} else "ellipse"
                yield MeasuredHole(f.center.x,f.center.y,long,short,angle,shape if long>short+EPS else "circle")
        # Excellon represents G85 and a straight routed slot as a thin centre
        # path plus the tool diameter. Omit connected and curved route chains
        # rather than calling each toolpath segment a separate hole.
        degree=Counter(key(p) for d in layer.draws for p in (d.start,d.end))
        for d in layer.draws:
            if (d.arc or d.polarity!="D" or not d.aperture.is_round
                    or degree[key(d.start)]!=1 or degree[key(d.end)]!=1):
                continue
            dx,dy=d.end.x-d.start.x,d.end.y-d.start.y
            dia=d.aperture.size_x
            span=hypot(dx,dy)
            if not isfinite(span) or not isfinite(dia) or dia<=0 or span<=EPS:
                continue
            yield MeasuredHole((d.start.x+d.end.x)/2,(d.start.y+d.end.y)/2,
                               span+dia,dia,atan2(dy,dx),"slot")


def hole_pick_score(hole,p,radius,order=0):
    if abs(p[0]-hole.x)>hole.major/2+radius or abs(p[1]-hole.y)>hole.major/2+radius:
        return None
    gap=hole.picker_gap(p)
    if gap<=0:
        return 0,hole.major*hole.minor,order
    if gap<=radius:
        return 1,gap,order
    return None


def pick_hole(board,p: tuple,radius: float):
    """Pick by the true hole shape, independently of layer visibility."""
    best=None
    for i,h in enumerate(board_holes(board)):
        score=hole_pick_score(h,p,radius,i)
        if score is not None and (best is None or score<best[0]):
            best=score,h
    return best[1] if best else None


def hole_pitch(a: MeasuredHole,b: MeasuredHole) -> dict:
    """Centre pitch, axis distances and clearance along the line joining centres."""
    x,y=b.x-a.x,b.y-a.y
    pitch=hypot(x,y)
    gap=None if pitch<=EPS else pitch-a.along(x/pitch,y/pitch)-b.along(-x/pitch,-y/pitch)
    return {"a": a.center, "b": b.center, "dia_a": a.minor, "dia_b": b.minor,
            "pitch": pitch, "dx": abs(x), "dy": abs(y), "gap": gap}


def snap_point(geoms: list[LayerGeometry], p: tuple, radius: float) -> tuple:
    """Snap to feature points (draw endpoints, flash centres); else raw point."""
    best = None
    for geom in geoms:
        from .model import Bounds
        rect = Bounds(p[0] - radius, p[1] - radius, p[0] + radius, p[1] + radius)
        order = geom.visible_items(rect)
        indices = range(len(geom.items)) if order is None else order
        for uid in indices:
            item = geom.items[uid]
            candidates = []
            if isinstance(item, _Stroke):
                pts = stroke_polyline(item.path)
                if pts:
                    candidates = [pts[0], pts[-1]]
            elif isinstance(item, _Fill) and item.anchor is not None:
                candidates = [(item.anchor.x, item.anchor.y)]
            for c in candidates:
                d = hypot(p[0] - c[0], p[1] - c[1])
                if d <= radius and (best is None or d < best[1]):
                    best = (c, d)
    return best[0] if best is not None else p