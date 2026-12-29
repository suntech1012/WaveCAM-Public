"""Manual bridges on facing circular arcs and inclined exterior strokes.

s is distance along a seam, n is the across-gap coordinate. Source primitives
are authoritative, including at tangencies. Bounds only identify neighbours.
The existing contour planner still checks the cutter and the complete panel.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import atan, ceil, degrees, hypot, isfinite, sqrt

import shapely as sh

from .model import Point, arc_points
from .panelplan import _segments, cell_transform

EPS = 1.e-7
MIN_RADIUS = 1.0
MAX_TILT = 40.
MAX_NORMAL_ERROR = 30.
MAX_SHOULDER_ERROR = 75.
MAX_GAP = 6.
INSET = .02
HOLE_ALLOWANCE = .005


def _xy(axis, n, s):
    return (n,s) if axis == "X" else (s,n)


@dataclass(frozen=True, slots=True)
class EdgeBridge:
    key: tuple[str, int, int]
    at: float
    contacts: tuple[Point, Point]
    kinds: tuple[str, str]
    outline: tuple[Point, ...]
    holes: tuple[Point, ...]
    gap_bounds: tuple[float, float]
    normal_error: float
    shoulder_error: float
    section: tuple[Point, ...]

    @property
    def shape(self):
        return sh.Polygon([(p.x,p.y) for p in self.outline])

    def web(self, width):
        a,b = self.contacts
        axis = self.key[0]
        n,s = _xy(axis,a.x,a.y)
        m,_ = _xy(axis,b.x,b.y)
        return sh.box(*_xy(axis,n-.04,s-width/2), *_xy(axis,m+.04,s+width/2))

    def split(self):
        return sh.LineString([(pt.x,pt.y) for pt in self.section]).buffer(.01,cap_style="flat")

    def evidence(self):
        return dict(key=self.key, local_mm=self.at, kinds=self.kinds,
                    contacts_mm=[(q.x,q.y) for q in self.contacts], gap_range_mm=self.gap_bounds,
                    normal_error_deg=self.normal_error, shoulder_bound_deg=self.shoulder_error,
                    holes_mm=[(q.x,q.y) for q in self.holes])


@dataclass(frozen=True, slots=True)
class _Stroke:
    """Monotone segment of a true line or convex arc in (n,s) coordinates."""
    lo: float
    hi: float
    n: float
    s: float
    slope: float
    radius: float
    side: int

    def value(self, y, offset=0.):
        if self.radius:
            square = (self.radius+offset)**2-(y-self.s)**2
            if square < -EPS:
                raise ValueError("圆弧超出有效定义区间")
            return self.n+self.side*sqrt(max(0.,square))
        return self.n+(y-self.s)*self.slope+self.side*offset*hypot(1,self.slope)

    def derivative(self, y):
        if not self.radius:
            return self.slope
        h = self.value(y)-self.n
        if abs(h)<EPS:
            raise ValueError("圆弧切向过陡")
        return (self.s-y)/h

    def angle(self,y):
        return degrees(atan(self.derivative(y)))

    def offset_s(self,y,d):
        if self.radius:
            return y+(y-self.s)*d/self.radius
        return y-self.side*d*self.slope/hypot(1,self.slope)

    @property
    def kind(self):
        return "arc" if self.radius else "slope" if abs(self.slope)>EPS else "line"


def _strokes(board, profile, axis, transform, side):
    sx,sy,ox,oy=transform
    def project(pt):
        return _xy(axis, sx*pt.x+ox, sy*pt.y+oy)
    # The global certificate verifies all loops. Only draws wholly belonging
    # to its outer ring are candidates, never an internal slot or an arc chord.
    edges={frozenset(e) for e in _segments(profile.contours[0])}
    layer, = [l for l in board.layers if l.kind=="板框"]
    seen=set()
    for d in layer.draws:
        ps = arc_points(d.start,d.end,d.center,d.clockwise) if d.arc else [d.start,d.end]
        ps[0],ps[-1]=d.start,d.end
        source=[frozenset(e) for e in zip(ps,ps[1:])]
        if any(e not in edges for e in source):
            continue
        if any(e in seen for e in source) or len(set(source))!=len(source):
            raise ValueError("原始外框线弧重复，无法唯一确定接点")
        seen.update(source)
        n,s = project(d.start)
        m,t = project(d.end)
        lo,hi=sorted((s,t))
        if hi-lo<EPS:
            continue
        if not d.arc:
            yield _Stroke(lo,hi,n,s,(m-n)/(t-s),0.,side)
            continue
        cn,cs=project(d.center)
        r=hypot(n-cn,s-cs)
        if r<MIN_RADIUS-EPS or abs(hypot(m-cn,t-cs)-r)>EPS:
            continue
        # Restrict to the outward semicircle. Check the exact angular sweep:
        # on this branch s is monotone, including a quadrant endpoint.
        delta = (1 if t>s else -1) * side
        reflected = sx*sy*(-1 if axis=="Y" else 1)
        if (min((n-cn)*side,(m-cn)*side)<-EPS
                or delta != reflected*(-1 if d.clockwise else 1)):
            continue
        yield _Stroke(lo,hi,cn,cs,0.,r,side)


class _Face:
    def __init__(self, strokes, low, high, side):
        relevant=[e for e in strokes if e.lo<high-EPS and e.hi>low+EPS]
        if len(relevant)>256:
            raise ValueError("接点附近原始线弧过多，不能确认唯一支撑")
        knots=sorted({low,high}|{x for e in relevant for x in (e.lo,e.hi) if low<x<high})
        self.parts=[]
        for a,b in zip(knots,knots[1:]):
            if b-a<EPS:
                continue
            mid=(a+b)/2
            opts=[e for e in relevant if e.lo<=mid<=e.hi]
            if not opts:
                raise ValueError("缺少覆盖整座桥的真实板边，需凸圆弧或相切直边")
            e=max(opts,key=lambda q:side*q.value(mid))
            if max(abs(e.angle(a)),abs(e.angle(b)))>MAX_TILT+EPS:
                raise ValueError("桥肩倾角超过 40°，请靠近切点或缩短孔排")
            if self.parts:
                prev=self.parts[-1][2]
                if abs(prev.value(a)-e.value(a))>EPS or abs(prev.derivative(a)-e.derivative(a))>EPS:
                    raise ValueError("桥跨越非相切的板边转角")
            self.parts.append((a,b,e))
        if not self.parts:
            raise ValueError("无有效接点")

    def find(self,y,offset=0.):
        for a,b,e in self.parts:
            if e.offset_s(a,offset)-EPS<=y<=e.offset_s(b,offset)+EPS:
                return e
        raise ValueError("邮票孔偏置超出真实板边")

    def value(self,y):
        return self.find(y).value(y)

    def holes(self,axis,centre,p):
        # The spin box is centre-to-centre chord distance, not projected
        # pitch or distance travelled along a circle. On this bounded slope
        # graph the chord grows strictly in either direction.
        offset=p.mouse_bite_diameter/2+HOLE_ALLOWANCE
        step=p.mouse_bite_spacing
        def q(s):
            return _xy(axis,self.find(s,offset).value(s,offset),s)
        def solve(distance,hi):
            lo=0.
            for _ in range(42):
                v=(lo+hi)/2
                if distance(v)<step:
                    lo=v
                else:
                    hi=v
            return (lo+hi)/2
        def chord(a,b):
            x,y=q(a)
            u,v=q(b)
            return hypot(x-u,y-v)
        t=solve(lambda d:chord(centre-d,centre+d),step/2)
        left,right=centre-t,centre+t
        coords=[left,right]
        for _ in range(p.mouse_bite_count//2-1):
            left-=solve(lambda d:chord(left,left-d),step)
            right+=solve(lambda d:chord(right,right+d),step)
            coords=[left,*coords,right]
        row=tuple(Point(*(round(v,6) for v in q(s))) for s in coords)
        if any(abs(hypot(a.x-b.x,a.y-b.y)-step)>2.e-6 for a,b in zip(row,row[1:])):
            raise ValueError("弧边实际孔距不符")
        return row


def validate_picks(p, profile):
    if not p.edge_picks:
        return
    if (not p.contour_route or p.separation!="route" or not p.mouse_bite or profile.rectangular
            or p.groups!=1 or not 2<=p.mouse_bite_count<=12 or p.mouse_bite_count%2):
        raise ValueError("曲斜边需异形沿边锣槽，每边一组，每排 2–12 个偶数孔")
    if (not isinstance(p.edge_picks,tuple) or len(p.edge_picks)>256
            or any(not isinstance(k,tuple) or len(k)!=4 for k in p.edge_picks)):
        raise ValueError("曲斜边选点需为有效的四元组，每板限 256 段")
    if (p.mouse_bite_count-1)*p.mouse_bite_spacing+p.mouse_bite_diameter+.2>24:
        raise ValueError("曲斜边桥宽超过 24 mm")
    keys=set()
    manual={entry[:3] for entry in p.manual_bridge_centers}
    for axis,seam,idx,at in p.edge_picks:
        n,m,low,high=((p.cols,p.rows,p.rail_left,p.rail_right) if axis=="X"
                      else (p.rows,p.cols,p.rail_bottom,p.rail_top))
        key=axis,seam,idx
        if (axis not in ("X","Y") or type(seam) is not int or type(idx) is not int
                or not (1-int(low)<=seam<n+int(high)) or not 0<=idx<m or key in keys|manual
                or type(at) not in (int,float) or not isfinite(at)):
            raise ValueError("曲斜边接点重复或与当前板间隙不符")
        keys.add(key)


def make_bridge(board, profile, p, array, pitch, cells, units, rails, pick, guard):
    """Build an overlap strip from two certified supports, then prove ownership."""
    axis,seam,idx,at=pick
    x_axis=axis=="X"
    span=profile.bounds.height if x_axis else profile.bounds.width
    origin=(array[1]+idx*pitch[1] if x_axis else array[0]+idx*pitch[0])
    centre=origin+at
    half=((p.mouse_bite_count-1)*p.mouse_bite_spacing+p.mouse_bite_diameter+.2)/2
    lo,hi=centre-half,centre+half
    if lo<origin+EPS or hi>origin+span-EPS:
        raise ValueError("桥肩超出单板跨度")
    count=p.cols if x_axis else p.rows
    along=(lambda i:idx*p.cols+i) if x_axis else (lambda i:i*p.cols+idx)
    faces=[]
    owners=[]
    for side,peer in ((1,seam-1),(-1,seam)):
        if peer in (-1,count):
            n=(array[0]-p.gap_x if peer<0 else array[2]+p.gap_x) if x_axis else (
                array[1]-p.gap_y if peer<0 else array[3]+p.gap_y)
            test=sh.Point(*_xy(axis,n-side*.04,centre))
            owner,=[sh.box(*b) for b in rails if sh.box(*b).contains(test)]
            strokes=[_Stroke(lo,hi,n,centre,0.,0.,side)]
        else:
            i=along(peer)
            owner=units[i]
            bounds=profile.bounds
            transform=cell_transform((bounds.left,bounds.bottom,bounds.right,bounds.top),
                                     *cells[i],p.alternate)
            strokes=_strokes(board,profile,axis,transform,side)
        owners.append(owner)
        faces.append(_Face(strokes,lo,hi,side))
    a,b=faces
    first,last=a.find(centre),b.find(centre)
    if first.kind==last.kind=="line":
        raise ValueError("请在真实圆弧或斜边选点，普通直边请用手动放置")
    mismatch=abs(first.angle(centre)-last.angle(centre))
    if mismatch>MAX_NORMAL_ERROR+EPS:
        raise ValueError("接点相对法向偏差超过 30°")
    # Extremes of each monotone angle are at the ends of a piece. Combine
    # endpoint ranges conservatively, including every tangent transition.
    knots=sorted({v for f in faces for l,h,_ in f.parts for v in (l,h)})
    ss=[]
    error=0.
    for left,right in zip(knots,knots[1:]):
        if right-left<EPS:
            continue
        angles=[]
        for face in faces:
            e=face.find((left+right)/2)
            angles.append([e.angle(left),e.angle(right)])
        error=max(error,max(abs(u-v) for u in angles[0] for v in angles[1]))
        # <= 0.01 mm between stations, arc radius >=1, tilt <=40°.
        # Interpolation error <= 0.000029 mm from the second derivative.
        n=max(1,ceil((right-left)/.01))
        ss.extend(left+(right-left)*i/n for i in range(n))
    ss.append(hi)
    if error>MAX_SHOULDER_ERROR+EPS:
        raise ValueError("两侧桥肩法向不匹配，请缩短孔排")
    centers=[(a.value(y),b.value(y),y) for y in ss]
    gaps=[v-u for u,v,y in centers]
    if min(gaps)-.00006<=max(p.router_bit_diameter+2*guard,2*p.mouse_bite_diameter+.11) or max(gaps)+.00006>MAX_GAP:
        raise ValueError("真实跨距不足或超过 6 mm")
    def region(fn,gn):
        left=[_xy(axis,fn(u,v),y) for u,v,y in centers]
        right=[_xy(axis,gn(u,v),y) for u,v,y in reversed(centers)]
        return sh.Polygon(left+right)
    strips=(region(lambda u,v:u-.04,lambda u,v:u-INSET),
            region(lambda u,v:v+INSET,lambda u,v:v+.04))
    corridor=region(lambda u,v:u+.005,lambda u,v:v-.005)
    if not all(owner.covers(strip) and owner.disjoint(corridor)
               for owner,strip in zip(owners,strips)):
        raise ValueError("真实板边内侧缺少连续支撑或间隙受阻")
    patch=region(lambda u,v:u-INSET,lambda u,v:v+INSET)
    if not patch.is_valid:
        raise ValueError("桥形退化")
    contacts=tuple(Point(*_xy(axis,f.value(centre),centre)) for f in faces)
    if any(o.boundary.distance(sh.Point(q.x,q.y))>profile.arc_margin+EPS
           for q,o in zip(contacts,owners)):
        raise ValueError("解析接点与已核验外缘不符")
    holes=tuple(pt for f in faces for pt in f.holes(axis,centre,p))
    if any(min(sh.Point(q.x,q.y).distance(o) for o in owners)<p.mouse_bite_diameter/2+.002
           for q in holes):
        raise ValueError("沿边孔排侵入原板或边条")
    # Slice across the gap centre, extending into the cutter channel at both ends.
    reach=p.router_bit_diameter/2+.01
    spine=[Point(*_xy(axis,(u+v)/2,y)) for u,v,y in centers]
    for i,off in [(0,-reach),(-1,reach)]:
        n,y=_xy(axis,spine[i].x,spine[i].y)
        pt=Point(*_xy(axis,n,y+off))
        if i==0: spine.insert(0,pt)
        else: spine.append(pt)
    tab=EdgeBridge((axis,seam,idx),at,contacts,(first.kind,last.kind),
                   tuple(Point(x,y) for x,y in patch.exterior.coords[:-1]),holes,
                   (min(gaps)-.00006,max(gaps)+.00006),mismatch,error,tuple(spine))
    if not all(o.distance(tab.split())>profile.arc_margin+EPS for o in owners):
        raise ValueError("去桥截面与原板相交")
    return tab
