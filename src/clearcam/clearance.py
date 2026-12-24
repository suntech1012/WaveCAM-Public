"""Geometry of shortest clearances for explicitly picked CAM features."""
from __future__ import annotations
from dataclasses import dataclass
from math import cos,hypot,sin
from pathlib import Path
from PySide6.QtCore import QPointF,QRectF,Qt
from PySide6.QtGui import QPainterPath,QPainterPathStroker,QTransform
from .measure import (MeasuredHole,point_segment_closest,segment_segment_closest,
                      point_item_distance)
from .model import Bounds,arc_points
from .render import _Stroke
COPPER_KINDS=frozenset({"顶层线路","底层线路","内层线路"})
SOURCE_EDGE_SUFFIXES=frozenset({".gko",".gml",".outline"})
_GEOM_SCALE=40.
_MAX_SEGMENT_PAIRS=900_000

@dataclass(slots=True)
class Feature:
    kind:str
    key:object
    path:QPainterPath
    label:str
    hole:MeasuredHole|None=None

def _line(points):
    path=QPainterPath()
    path.moveTo(*points[0])
    for pt in points[1:]:
        path.lineTo(*pt)
    return path

def _stroke(path,width):
    pen=QPainterPathStroker()
    pen.setWidth(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCurveThreshold(.01)
    return pen.createStroke(path)

def _axis(h):
    half=(h.major-h.minor)/2.
    dx,dy=half*cos(h.angle),half*sin(h.angle)
    return (h.x-dx,h.y-dy),(h.x+dx,h.y+dy)

def hole_feature(h):
    if h.shape=="slot":
        path=_stroke(_line(_axis(h)),h.minor)
    else:
        path=QPainterPath()
        path.addEllipse(QPointF(0.,0.),h.major/2,h.minor/2)
        path=QTransform().translate(h.x,h.y).rotateRadians(h.angle).map(path)
    return Feature("hole",h,path,"孔边",h)

def _item_path(it):
    return _stroke(it.path,it.pen_key[1]) if isinstance(it,_Stroke) else it.path

def _segments(path):
    scale=_GEOM_SCALE
    result=[]
    for poly in path.toSubpathPolygons(QTransform.fromScale(scale,scale)):
        points=[(p.x()/scale,p.y()/scale) for p in poly]
        result.extend((a,b) for a,b in zip(points,points[1:]) if a!=b)
    return result

def _pick_board_edge(board,p,radius):
    """Explicit finished profile only. Do not use inferred board bodies or rout strokes."""
    candidates=[]
    for layer in board.layers:
        ff=layer.file_function[:1]
        if (layer.negative or layer.kind!="板框" or not layer.visible
                or not (ff==("profile",) or Path(layer.name).suffix.lower() in SOURCE_EDGE_SUFFIXES)):
            continue
        # File-function explicit NP/P classification marks border centreline.
        if any(d.polarity!="D" for d in layer.draws):
            continue
        for i,d in enumerate(layer.draws):
            points=arc_points(d.start,d.end,d.center,d.clockwise) if d.arc and d.center else (d.start,d.end)
            poly=[(q.x,q.y) for q in points]
            if len(poly)<2:
                continue
            score=min(hypot(p[0]-c[0],p[1]-c[1]) for a,b in zip(poly,poly[1:]) for c in (point_segment_closest(p,a,b),))
            if score<=radius:
                candidates.append((score,Feature("edge",(id(layer),i),_line(poly),"原始板边")))
    return min(candidates,key=lambda t:t[0]) if candidates else None

def pick_feature(board,renderer,p,radius,hole,copper_layers):
    if hole and hole.picker_gap(p)<=0:
        return hole_feature(hole)
    edge=_pick_board_edge(board,p,radius)
    if edge and edge[0]<=radius*.55:
        return edge[1]
    search=Bounds(p[0]-radius,p[1]-radius,p[0]+radius,p[1]+radius)
    match=None
    at=QPointF(*p)
    for layer in copper_layers:
        if layer.kind not in COPPER_KINDS or layer.negative or not layer.visible:
            continue
        g=renderer.geometry(layer)
        order=g.visible_items(search)
        for i in (range(len(g.items)) if order is None else order):
            it=g.items[i]
            b=it.bounds
            if (it.polarity!="D" or b.right<search.left or b.left>search.right
                    or b.top<search.bottom or b.bottom>search.top):
                continue
            d,_=point_item_distance(p,it)
            score=max(0.,d)
            if score>radius or (match is not None and score>=match[0]):
                continue
            path=_item_path(it)
            # Replay local clears after this object. Later dark objects are
            # separate selectable copper features, not part of this feature.
            candidate=g.visible_items(b)
            for n in (range(i+1,len(g.items)) if candidate is None else candidate):
                if n>i and g.items[n].polarity=="C":
                    erase=_item_path(g.items[n])
                    if path.boundingRect().intersects(erase.boundingRect()):
                        path=path.subtracted(erase)
            if path.isEmpty() or (d<=0 and not path.contains(at)):
                continue
            if d>0 and not path.contains(at):
                score=min((hypot(p[0]-c[0],p[1]-c[1]) for a,b in _segments(path)
                           for c in (point_segment_closest(p,a,b),)),default=float("inf"))
                if score>radius or (match is not None and score>=match[0]):
                    continue
            match=score,Feature("copper",(id(layer),i),path,"铜图元 · "+(layer.display_name or layer.name))
    if match:
        return match[1]
    if edge:
        return edge[1]
    return hole_feature(hole) if hole else None

def _nearest_pairs(a,b):
    if len(a)*len(b)>_MAX_SEGMENT_PAIRS:
        raise ValueError("所选轮廓过于复杂，请放大后选独立焊盘、短铜线或板边段")
    best=None
    for p,q in a:
        for r,s in b:
            u,v=segment_segment_closest(p,q,r,s)
            d=hypot(u[0]-v[0],u[1]-v[1])
            if best is None or d<best[0]:
                best=d,u,v
            if d<1e-10:
                return best
    if best is None:
        raise ValueError("没有可测的有效边界")
    return best

def clearance(a,b):
    """Find witnesses on actual occupied boundaries, not centreline offsets."""
    if a.kind==b.kind=="hole" and a.hole.shape!="ellipse" and b.hole.shape!="ellipse":
        p,q=segment_segment_closest(*_axis(a.hole),*_axis(b.hole))
        x,y=q[0]-p[0],q[1]-p[1]
        d=hypot(x,y); r,s=a.hole.minor/2,b.hole.minor/2
        if d<=r+s:
            mid=max(0.,d-s)
            w=(p[0]+mid*x/d,p[1]+mid*y/d) if d>1.e-12 else p
            return dict(distance=0.,a=w,b=w,exact=True,contact=True)
        u=(p[0]+r*x/d,p[1]+r*y/d);v=(q[0]-s*x/d,q[1]-s*y/d)
        return dict(distance=d-r-s,a=u,b=v,exact=True,contact=False)
    aa,bb=_segments(a.path),_segments(b.path)
    d,p,q=_nearest_pairs(aa,bb)
    # A solid can enclose another without an edge crossing. Native board
    # edges are unfilled centreline curves and only serve as boundaries.
    inside=(a.kind!="edge" and a.path.contains(QPointF(*q))) or (
            b.kind!="edge" and b.path.contains(QPointF(*p)))
    if inside or d<1e-8:
        w=q if a.kind!="edge" and a.path.contains(QPointF(*q)) else p
        return dict(distance=0.,a=w,b=w,exact=False,contact=True)
    return dict(distance=d,a=p,b=q,exact=False,contact=False)
