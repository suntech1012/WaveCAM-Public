"""Ordered positive copper in mm. Surviving features form an implicit union."""
from collections import Counter
from dataclasses import dataclass, replace
from itertools import chain
import math

from shapely import LineString, MultiLineString, MultiPoint, Point as XY, Polygon, STRtree, box, union_all
from shapely.errors import GEOSException
from shapely.geometry.base import BaseGeometry

from .model import Draw, Flash, Layer, Point, Region
from .dfm_nominal import _segments, serious_warnings

# Maximum chord sagitta for a circular boundary needed in a Boolean operation.
CHORD_MM = 0.0001


def _xy(p):
    if not all(map(math.isfinite, (p.x, p.y))):
        raise ValueError("坐标无效")
    return p.x, p.y


def _axis(a, b):
    return XY(a) if a == b else LineString([a, b])


def _placement(center, rotation):
    x, y = _xy(center)
    # Keep shared edges coincident under exact quarter turns.
    rotation = math.remainder(rotation, 360)
    if rotation % 90 == 0:
        c, s = ((1,0), (0,1), (-1,0), (0,-1))[int(rotation/90)]
    else:
        theta = math.radians(rotation)
        c, s = math.cos(theta), math.sin(theta)

    def place(u, v):
        return _xy(Point(x + (c*u - s*v), y + (s*u + c*v)))

    return place


@dataclass(frozen=True)
class Feature:
    # Exact Minkowski sum of core and a disk. A clipped polygon has radius 0.
    core: BaseGeometry
    radius: float
    point: Point
    approximate: bool = False
    flash: Flash | None = None

    def distance(self, target):
        return max(0., self.core.distance(target) - self.radius)

    def surface(self):
        if not self.radius:
            return self.core
        angle = math.acos(max(0., 1 - CHORD_MM / self.radius))
        if angle < math.pi / 4096:
            raise ValueError("圆弧离散超出预算")
        return self.core.buffer(self.radius, quad_segs=max(16, math.ceil(math.pi / (4*angle))))


def _polygon(points, holes=()):
    polygon = Polygon(points, holes)
    if not polygon.is_valid or not 0 < polygon.area < math.inf:
        raise ValueError("无效多边形")
    return polygon


def _split_ring(ring):
    """Remove only exact opposite edge pairs connecting disjoint simple cycles."""
    if len(ring) < 4 or ring[0] != ring[-1]:
        raise ValueError("区域未闭合")
    coords = list(map(_xy, ring))
    edges = set(zip(coords, coords[1:]))
    if len(edges) != len(coords)-1 or any(a == b for a,b in edges):
        raise ValueError("区域边重复或退化")
    if len(set(coords)) == len(edges):
        return [_polygon(coords)], []

    bridges = []
    degree = Counter()
    following = {}
    for a,b in edges:
        if (b,a) in edges:
            degree[a] += 1
            if a < b:
                bridges.append((a,b))
        elif a in following:
            raise ValueError("区域边界分叉")
        else:
            following[a] = b
    if set(following) != set(following.values()) or any(
            n != (1 if p in following else 2) for p,n in degree.items()):
        raise ValueError("区域回桥端点无效")
    rings = []
    while following:
        start = next(iter(following))
        path = [start]
        while True:
            path.append(following.pop(path[-1]))
            if path[-1] == start:
                break
        rings.append(_polygon(path))
    # The original walk is connected. Contract each cycle to a vertex and
    # require a tree, excluding retraced chords and redundant connections.
    if len(edges)-len(bridges)-len(set(coords))+1 != len(rings):
        raise ValueError("区域回桥成环")
    return rings, bridges


def _touching_cycles(contour):
    """Exact disjoint interiors touching only at repeated vertices; reject ambiguity."""
    if len(contour)<4 or contour[0]!=contour[-1]:return None
    coords=list(map(_xy,contour))
    edges=set(zip(coords,coords[1:]))
    if len(edges)!=len(coords)-1 or any(a==b or (b,a) in edges for a,b in edges):return None
    path=[];positions={};faces=[]
    for pt in coords:
        if pt in positions:
            i=positions[pt];cycle=path[i:]+[pt]
            if len(cycle)<4:return None
            face=_polygon(cycle);faces.append(face)
            for removed in path[i+1:]:positions.pop(removed)
            del path[i+1:]
        else:
            positions[pt]=len(path);path.append(pt)
    if len(faces)<2 or len(path)!=1 or len(faces)>512:return None
    tree=STRtree(faces)
    for i,face in enumerate(faces):
        for j in tree.query(face,predicate="intersects"):
            j=int(j)
            if j<=i:continue
            other=faces[j]
            if face.intersection(other).area>0:return None
            shared=face.boundary.intersection(other.boundary)
            if shared.geom_type not in ("Point","MultiPoint"):return None
            common=set(face.exterior.coords)&set(other.exterior.coords)
            if not common or not shared.equals(MultiPoint(list(common))):return None
    result=union_all(faces)
    return result if result.is_valid and result.area>0 else None

def _region(obj):
    # Consecutive duplicate coordinates create zero-length edges, no material
    # contribution. Removing ONLY those is lossless; non-consecutive repeated
    # edges still require exact validated topology.
    cleaned=[]
    for contour in obj.contours:
        pts=[]
        for pt in contour:
            if not pts or pt!=pts[-1]:pts.append(pt)
        cleaned.append(tuple(pts))
    obj=replace(obj,contours=tuple(cleaned))
    if len(obj.contours)==1:
        contour=obj.contours[0]
        try:touching=_touching_cycles(contour)
        except (ValueError,GEOSException):touching=None
        if touching is not None:return Feature(touching,0.,contour[0])
    # Dense planes commonly contain hundreds of antipad contours. Keep a
    # strict bounded topology budget, but avoid an arbitrary 512-ring cutoff.
    # Source topology is never repaired or simplified to fit the budget.
    if len(obj.contours) > 4096 or sum(map(len, obj.contours)) > 500_000:
        raise ValueError("区域轮廓或顶点超限")
    rings, bridges = [], []
    for contour in obj.contours:
        polygons, links = _split_ring(contour)
        rings.extend(polygons)
        bridges.extend(links)
        if len(rings) > 4096:
            raise ValueError("区域轮廓过多")
    if not rings:
        raise ValueError("区域缺少轮廓")
    boundaries = MultiLineString([p.exterior for p in rings])
    if not boundaries.is_simple:
        raise ValueError("区域轮廓相交或接触")
    if bridges:
        lines = MultiLineString(bridges)
        degrees = Counter(chain.from_iterable(bridges))
        if max(degrees.values()) > 2:
            raise ValueError("区域回桥分叉")
        ends = [p for p,n in degrees.items() if n == 1]
        if not lines.is_simple or not lines.intersection(boundaries).equals(MultiPoint(ends)):
            raise ValueError("区域回桥穿越边界")

    # With strictly disjoint boundaries, the smallest enclosing ring is the
    # immediate parent. Even levels start new surfaces, odd levels cut holes.
    rings.sort(key=lambda p: p.area, reverse=True)
    depths, holes = [], [[] for _ in rings]
    index = STRtree(rings)
    visits = 0
    for i, ring in enumerate(rings):
        # A container must overlap the envelope, then strictly contain the
        # entire ring. Source boundaries were already checked disjoint.
        candidates = index.query(ring)
        visits += len(candidates)
        if visits > 2_000_000:
            raise ValueError("区域嵌套查询超限")
        parent = next((j for j in sorted((int(k) for k in candidates if k < i), reverse=True)
                       if rings[j].contains(ring)), None)
        depth = 0 if parent is None else depths[parent]+1
        depths.append(depth)
        if depth % 2:
            holes[parent].append(ring.exterior)
    faces = [_polygon(p.exterior, holes[i]) if holes[i] else p
             for i,p in enumerate(rings) if depths[i] % 2 == 0]
    return Feature(faces[0] if len(faces) == 1 else union_all(faces), 0., obj.contours[0][0])



def _advisory_retrace_region(obj):
    """Advisory only: exact balanced edges plus nonintersecting simple residual
    rings and isolated straight bridge/spur graph. Does not legalize Gerber.
    No coordinate snapping, polygon repair, or tolerance-based edge matching."""
    if obj.polarity!="D" or len(obj.contours)!=1:
        raise ValueError("仅可对单一正片轮廓给出回桥候选")
    pts=[]
    for p in obj.contours[0]:
        q=_xy(p)
        if not pts or pts[-1]!=q:pts.append(q)
    if len(pts)<4 or pts[0]!=pts[-1] or len(pts)>100000:
        raise ValueError("候选轮廓未闭合或超限")
    edges=Counter(zip(pts,pts[1:]))
    # Narrow recovery: exact reverse paired edges; repeated same-direction
    # edges are still ambiguous, never simplify them.
    if any(a==b or n!=1 for (a,b),n in edges.items()):
        raise ValueError("候选有重复边")
    bridges=[(a,b) for a,b in edges if a<b and (b,a) in edges]
    if not bridges:raise ValueError("无精确反向回桥")
    rest=[(a,b) for a,b in edges if (b,a) not in edges]
    following=dict(rest)
    if len(rest)!=len(following) or set(following)!=set(following.values()):
        raise ValueError("候选剩余边不是唯一闭合环")
    rings=[];origin_of={}
    while following:
        start=next(iter(following));path=[start]
        while True:
            path.append(following.pop(path[-1]))
            if path[-1]==start:break
        poly=_polygon(path)
        for v in path[:-1]:origin_of[v]=len(rings)
        rings.append(poly)
        if len(rings)>512:raise ValueError("候选轮廓过多")
    if not rings:raise ValueError("候选无剩余轮廓")
    boundaries=MultiLineString([p.exterior for p in rings])
    if not boundaries.is_simple:raise ValueError("候选边界相交或接触")
    degrees=Counter(chain.from_iterable(bridges))
    if max(degrees.values())!=1:
        raise ValueError("候选回桥分叉或共享端点")
    parent=list(range(len(rings)))
    def root(i):
        while parent[i]!=i:i=parent[i]
        return i
    attached=set();leaf_count=0
    for a,b in bridges:
        ids=[origin_of[v] for v in (a,b) if v in origin_of]
        attached.update(v for v in (a,b) if v in origin_of)
        if not ids:raise ValueError("候选回桥无边界锚点")
        if len(ids)==1:leaf_count+=1
        else:
            x,y=map(root,ids)
            if x==y:raise ValueError("候选回桥成环或重走边界")
            parent[y]=x
    # Only isolated zero-area retraced spurs are admitted beyond strict
    # supported cut-ins; all surviving rings must remain connected in graph.
    if not leaf_count or len({root(i) for i in range(len(rings))})!=1:
        raise ValueError("候选没有可隔离的精确往返支线")
    lines=MultiLineString(bridges)
    if not lines.is_simple or not lines.intersection(boundaries).equals(MultiPoint(list(attached))):
        raise ValueError("候选回桥穿越或重叠真实边界")
    rings.sort(key=lambda p:p.area,reverse=True)
    depths=[];holes=[[] for _ in rings];outer_sign=None
    for i,ring in enumerate(rings):
        parent_i=next((j for j in reversed(range(i)) if rings[j].contains(ring)),None)
        depth=0 if parent_i is None else depths[parent_i]+1
        depths.append(depth)
        sign=ring.exterior.is_ccw
        if parent_i is None:
            if outer_sign is None:outer_sign=sign
            elif sign!=outer_sign:raise ValueError("候选外环方向冲突")
        elif sign==rings[parent_i].exterior.is_ccw:
            raise ValueError("候选嵌套环方向冲突")
        if depth%2:holes[parent_i].append(ring.exterior)
    faces=[_polygon(r.exterior,holes[i]) if holes[i] else r
           for i,r in enumerate(rings) if depths[i]%2==0]
    surface=faces[0] if len(faces)==1 else union_all(faces)
    if not surface.is_valid or surface.is_empty or surface.area<=0:
        raise ValueError("候选面无效")
    return Feature(surface,0.,obj.contours[0][0],True)

def _macro(obj):
    ap = obj.aperture
    if ap.shape not in ("MACRO", "AM") or len(ap.macro_geometry) > 24:
        raise ValueError("不支持的宏光圈")
    parts = []
    for atom in ap.macro_geometry:
        kind, *args, rotation = atom
        if not math.isfinite(rotation):
            raise ValueError("宏旋转无效")
        # Both rotations act about the aperture origin, including offsets.
        place = _placement(obj.center, rotation + ap.rotation)
        if kind == "C":
            diameter,u,v = args
            if not 0 < diameter < math.inf:
                raise ValueError("宏圆直径无效")
            parts.append(Feature(XY(place(u,v)), diameter/2, obj.center))
            continue
        if kind == "R":
            w,h,u,v = args
            if not (0 < w < math.inf and 0 < h < math.inf):
                raise ValueError("宏矩形尺寸无效")
            points = [place(u+i*w/2, v+j*h/2) for i,j in ((1,1),(-1,1),(-1,-1),(1,-1))]
        elif kind == "P":
            raw, = args
            if not 4 <= len(raw) <= 65 or raw[0] != raw[-1]:
                raise ValueError("宏轮廓未闭合或超出预算")
            points = [place(u,v) for u,v in raw[:-1]]
        else:
            raise ValueError("未知宏图元")
        if len(set(points)) != len(points):
            raise ValueError("宏轮廓退化")
        parts.append(Feature(_polygon(points), 0., obj.center))
    if len(parts) == 1:
        return parts[0]
    surface = union_all([p.surface() for p in parts])
    if not surface.is_valid or not 0 < surface.area < math.inf:
        raise ValueError("宏合并失败")
    return Feature(surface, 0., obj.center, any(p.radius for p in parts))



def _public_nominal_roundrect(obj):
    """Exact disk offset of the already-certified KiCad convex core.

    A macro name, apparent bounding box or decoded atoms alone are insufficient.
    Re-qualify original positive primitive records, parameters and bound.
    Public nominal inspection only: no shared strict copper admission.
    """
    from .parameter_macro import parameter_macro_record
    from .panel_keepout import _ROUND
    if not isinstance(obj, Flash) or obj.polarity != "D":
        raise ValueError("名义参数宏仅支持正片闪点")
    ap = obj.aperture
    if (ap.shape != "MACRO" or not ap.macro_name or ap.hole != 0
            or ap.macro_records != _ROUND or len(ap.macro_parameters) != 10
            or not all(map(math.isfinite, (ap.size_x, ap.size_y_or_x, ap.rotation)))
            or min(ap.size_x, ap.size_y_or_x) <= 0
            or parameter_macro_record(ap) is None):
        raise ValueError("原始圆角矩形参数宏证据不足")
    r = ap.macro_parameters[0]
    corners = tuple(zip(ap.macro_parameters[1:9:2], ap.macro_parameters[2:9:2]))
    local = _polygon(corners)
    if (not 0 < r < math.inf or len(set(corners)) != 4
            or not local.equals(local.convex_hull)):
        raise ValueError("参数宏凸核不明确")
    # For the verified primitive grammar, core + four edge strips + four
    # corner disks equals the Minkowski sum of the convex polygon and disk.
    pose = _placement(obj.center, ap.rotation)
    core = _polygon([pose(u, v) for u, v in corners])
    if not core.equals(core.convex_hull):
        raise ValueError("变换后参数宏凸核不明确")
    return Feature(core, r, obj.center)



def _public_nominal_outline(obj):
    """Re-qualify the existing single rotated-outline source grammar.
    Remove only consecutive equal vertices (zero-length edges), never repair
    invalid geometry, infer a polygon from bounds, or admit it to strict use.
    """
    from .parameter_macro import parameter_macro_record
    if not isinstance(obj, Flash) or obj.polarity != "D":
        raise ValueError("名义参数宏仅支持正片闪点")
    ap = obj.aperture
    if (ap.shape != "MACRO" or not ap.macro_name or ap.hole != 0
            or not all(map(math.isfinite, (ap.size_x, ap.size_y_or_x, ap.rotation)))
            or min(ap.size_x, ap.size_y_or_x) <= 0
            or len(ap.macro_records) != 1 or len(ap.macro_parameters) != 1
            or len(ap.macro_geometry) != 1 or parameter_macro_record(ap) is None):
        raise ValueError("原始旋转轮廓参数宏证据不足")
    fields = ap.macro_records[0].split(",")
    if fields[:2] != ["4", "1"] or fields[-1] != "$1":
        raise ValueError("旋转轮廓源语法不支持")
    kind, raw, rotation = ap.macro_geometry[0]
    if (kind != "P" or rotation != ap.macro_parameters[0] or not math.isfinite(rotation)
            or not 4 <= len(raw) <= 257 or raw[0] != raw[-1]):
        raise ValueError("旋转轮廓未闭合或源参数不一致")
    clean = []
    for xy in raw:
        if not clean or xy != clean[-1]:
            clean.append(xy)
    if len(clean) < 4 or clean[0] != clean[-1] or len(set(clean[:-1])) != len(clean)-1:
        raise ValueError("旋转轮廓含非连续重复边或顶点")
    # The original raw path must itself define a simple valid area and be
    # exactly topologically equal after removal of zero-length segments.
    original = _polygon(raw)
    local = _polygon(clean)
    if not original.equals(local):
        raise ValueError("原轮廓与零长度边剔除结果不一致")
    place = _placement(obj.center, rotation+ap.rotation)
    points = [place(x,y) for x,y in clean[:-1]]
    if len(set(points)) != len(points):
        raise ValueError("变换后旋转轮廓顶点退化")
    return Feature(_polygon(points), 0., obj.center)


def _shape(obj):
    if isinstance(obj, Region):
        return _region(obj)

    ap = obj.aperture
    w, h = ap.size_x, ap.size_y_or_x
    if (ap.hole or ap.macro_parameters
            or not all(map(math.isfinite, (w, h, ap.rotation))) or min(w, h) <= 0):
        raise ValueError("含孔、参数宏或无效光圈")
    if ap.macro_geometry and isinstance(obj, Flash):
        return _macro(obj)
    if ap.macro_name or ap.macro_geometry:
        raise ValueError("未解析宏或宏走线")
    if isinstance(obj, Draw):
        if ap.shape != "C" or w != h or (not obj.arc and obj.center is not None):
            raise ValueError("仅支持圆刀走线")
        if obj.arc:
            a,b,c=obj.start,obj.end,obj.center
            if c is None:raise ValueError("圆弧缺圆心")
            ra=math.hypot(a.x-c.x,a.y-c.y);rb=math.hypot(b.x-c.x,b.y-c.y)
            mismatch=abs(ra-rb)
            if mismatch>min(.00045,ra*.005):raise ValueError("圆弧端点误差超出预算")
            # Reserve measured endpoint rounding and bound total deviation to 0.001 mm.
            points = _segments(obj,max(CHORD_MM,2*mismatch+CHORD_MM),4096)
            axis = LineString(points)
            if not axis.is_valid or not axis.is_simple or axis.length <= 0:
                raise ValueError("圆弧退化")
            return Feature(axis, w/2, Point(*points[len(points)//2]), True)
        a, b = _xy(obj.start), _xy(obj.end)
        return Feature(_axis(a, b), w/2, Point((a[0]+b[0])/2, (a[1]+b[1])/2))
    if not isinstance(obj, Flash):
        raise ValueError("未知图元")
    if ap.shape == "C" and w == h:
        return Feature(XY(_xy(obj.center)), w/2, obj.center)
    rotate = _placement(obj.center, ap.rotation)
    if ap.shape in ("O", "OBROUND"):
        dx, dy = max(w-h, 0)/2, max(h-w, 0)/2
        return Feature(_axis(rotate(-dx, -dy), rotate(dx, dy)), min(w, h)/2, obj.center)
    if ap.shape in ("R", "RECT"):
        corners = [rotate(i*w/2, j*h/2) for i, j in ((1,1), (-1,1), (-1,-1), (1,-1))]
        return Feature(_polygon(corners), 0., obj.center)
    raise ValueError(f"不支持光圈 {ap.shape}")


def _ordered(layer):
    order = layer.verified_paint_order()
    groups = layer.draws, layer.flashes, layer.regions
    if order is None:
        if layer.paint_order_required():
            raise ValueError("缺少跨类型曝光顺序")
        yield from chain.from_iterable(groups)
    else:
        streams = tuple(map(iter, groups))
        for i in order:
            yield next(streams[i])


class CopperIndex:
    """Queryable layer snapshot. Empty and unsupported layers are distinct."""

    def __init__(self, features=(), error=None):
        self.error = error
        self.clipped_curves = False
        self.advisory_retraces = 0
        self.nominal_roundrects = 0
        self.nominal_outlines = 0
        self.features = tuple(features)
        self.tree = STRtree([f.core for f in self.features])
        self.max_radius = max((f.radius for f in self.features), default=0.)

    def nearest(self, target):
        """Return (unsigned surface distance, feature) for a Shapely geometry."""
        if self.error:
            raise ValueError(self.error)
        if target.is_empty or not target.is_valid:
            raise ValueError("查询几何无效")
        if not self.features:
            return None
        seed = self.tree.nearest(target)
        bound = self.features[seed].distance(target) + self.max_radius
        # A better feature must have a core within this expanded envelope.
        x, y, u, v = target.bounds
        ids = self.tree.query(box(x-bound, y-bound, u+bound, v+bound))
        gap, i = min((self.features[i].distance(target), int(i)) for i in chain([seed], ids))
        return gap, self.features[i]


def build_copper(layer: Layer, *, advisory_retraces=False, nominal_certified_macros=False) -> CopperIndex:
    """Subtract only later clears from each dark source. Repaints stay intact."""
    try:
        if layer.file_polarity not in ("", "positive") and not (
                layer.kind.endswith("阻焊") and layer.file_polarity == "negative"):
            raise ValueError("铜层文件极性不支持")
        if layer.negative or serious_warnings(layer):
            raise ValueError("负片或解析警告")
        dark, clear = [], []
        recovered=0;region_number=0;roundrects=0;outlines=0
        for i, obj in enumerate(_ordered(layer)):
            if obj.polarity not in ("D", "C"):
                raise ValueError("未知极性")
            if isinstance(obj,Region):
                region_number+=1
                try:shape=_shape(obj)
                except ValueError as exc:
                    if advisory_retraces and str(exc)=="区域回桥端点无效":
                        try:shape=_advisory_retrace_region(obj);recovered+=1
                        except ValueError as advisory_exc:
                            raise ValueError(f"区域 {region_number}：{exc}；候选拒绝：{advisory_exc}") from None
                    else:
                        point=obj.contours[0][0] if obj.contours and obj.contours[0] else None
                        at=f" (X {point.x:.5f}, Y {point.y:.5f})" if point else ""
                        raise ValueError(f"区域 {region_number}{at}：{exc}") from None
            elif nominal_certified_macros and isinstance(obj,Flash) and obj.aperture.macro_parameters:
                from .panel_keepout import _ROUND
                if obj.aperture.macro_records == _ROUND:
                    shape=_public_nominal_roundrect(obj);roundrects+=1
                else:
                    shape=_public_nominal_outline(obj);outlines+=1
            else:shape=_shape(obj)
            if isinstance(obj, Flash):
                shape = replace(shape, flash=obj)
            if obj.polarity == "C":
                clear.append((i, shape))
            elif shape.core.geom_type == "MultiPolygon":
                for part in shape.core.geoms:
                    p = part.representative_point()
                    dark.append((i, replace(shape, core=part, point=Point(p.x, p.y))))
            else:
                dark.append((i, shape))
        if not dark:
            return CopperIndex()
        if not clear:
            result=CopperIndex(f for _, f in dark);result.advisory_retraces=recovered
            result.nominal_roundrects=roundrects
            result.nominal_outlines=outlines;return result

        masks = [f.surface() for _, f in clear]
        tree = STRtree(masks)
        result = []
        for i, f in dark:
            x, y, u, v = f.core.bounds
            r = f.radius
            envelope = box(x-r, y-r, u+r, v+r)
            shape = None
            approx = f.approximate
            for j in sorted(tree.query(envelope)):
                k, mask = clear[j]
                if k <= i or f.core.distance(mask.core) > r + mask.radius:
                    continue
                if shape is None:
                    shape = f.surface()
                shape = shape.difference(masks[j])
                approx |= bool(r or mask.radius or mask.approximate)
                if shape.is_empty:
                    break
            if shape is None:
                result.append(f)
            elif not shape.is_empty:
                if not shape.is_valid or shape.area <= 0:
                    raise ValueError("裁剪结果无效")
                # Separated remnants may lie on opposite sides of the profile.
                if shape.geom_type not in ("Polygon", "MultiPolygon"):
                    raise ValueError("裁剪结果不是面")
                for part in getattr(shape, "geoms", (shape,)):
                    p = part.representative_point()
                    result.append(Feature(part, 0., Point(p.x, p.y), approx, f.flash))
        index = CopperIndex(result)
        # Retain uncertainty even when an approximate subtraction erased a feature.
        index.clipped_curves = any(f.radius or f.approximate for _, f in dark + clear)
        index.advisory_retraces=recovered
        index.nominal_roundrects=roundrects
        index.nominal_outlines=outlines
        return index
    except (ValueError, ArithmeticError, GEOSException, TypeError, AttributeError) as exc:
        return CopperIndex(error=f"{layer.name}：{exc}")


def edge_minimum(outline, indexes):
    """Signed legacy axis margin. A crossing polygon has zero separation."""
    import shapely

    loops, edges, closure = outline
    sources = []
    approximate = False
    for name, index in indexes:
        if index.error:
            return None, index.error
        sources.extend((name, f) for f in index.features)
        approximate |= index.clipped_curves
    if not sources:
        return None, "无可测剩余铜"
    try:
        board = Polygon()
        for loop in loops:
            shell = Polygon(loop)
            if not shell.is_valid:
                return None, "无效板框"
            board = board.symmetric_difference(shell)
        shapely.prepare(board)
        tree = STRtree([LineString(edge) for edge in edges])
        cores = [f.core for _, f in sources]
        inside = shapely.covers(board, cores)
        pairs, distances = tree.query_nearest(cores, all_matches=False, return_distance=True)
        if len(distances) != len(cores):
            return None, "板边测量不完整"
        best = None
        for i, d in zip(pairs[0], distances):
            name, f = sources[i]
            gap = float(d if inside[i] else -d) - f.radius
            if not math.isfinite(gap):
                return None, "板边距离无效"
            if best is None or gap < best[0]:
                best = gap, name, f.point, len(sources), closure
        note = f"测量 {len(sources)} 个剩余铜图元，负值表示越界，零值含相交。"
        if approximate or any(f.approximate for _, f in sources):
            note += f"铜层含圆弧或圆边布尔运算近似，圆边目标弦高 {CHORD_MM} mm；圆弧中心线近似误差 ≤0.001 mm，临界值需复核。"
        return best, note
    except (GEOSException, ValueError, ArithmeticError):
        return None, "板框几何运算失败"


class Components:
    """Connected sets of remaining exposures. Exact disk offsets for uncut pens."""

    def __init__(self, index):
        if index.error:
            raise ValueError(index.error)
        self.index = index
        fs = index.features
        self.approximate = index.clipped_curves or any(f.approximate for f in fs)
        parent = list(range(len(fs)))

        def root(i):
            while i != parent[i]:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        visits = 0
        for i, f in enumerate(fs):
            for j in self.candidates(f, 1e-10):
                if j >= i:
                    continue
                visits += 1
                if visits > 500000:
                    raise ValueError("连接候选超出预算")
                a, b = root(i), root(j)
                if a != b:
                    gap = f.core.distance(fs[j].core) - f.radius - fs[j].radius
                    if gap <= 0:
                        parent[b] = a
                    elif gap <= 1e-10:
                        raise ValueError("临界接触，连通性不确定")
        groups = {}
        for i in range(len(fs)):
            groups.setdefault(root(i), []).append(i)
        self.groups = list(groups.values())
        self.merged = len(fs) > len(groups)
        self.surfaces = [union_all([fs[i].surface() for i in group])
                         for group in self.groups]
        if any(g.is_empty or not g.is_valid or g.area <= 0 for g in self.surfaces):
            raise ValueError("退化面")
        self.tree = STRtree(self.surfaces)

    def candidates(self, feature, gap):
        radius = feature.radius + self.index.max_radius + gap
        x, y, u, v = feature.core.bounds
        return self.index.tree.query(box(x-radius, y-radius, u+radius, v+radius))

    def minimum(self):
        """Inscribed buffers give an upper bound. Refine on original cores."""
        if len(self.groups) < 2:
            return None
        _, ds = self.tree.query_nearest(self.surfaces, exclusive=True,
                                        all_matches=False, return_distance=True)
        if len(ds) != len(self.groups):
            raise ValueError("分量索引不完整")
        bound = float(min(ds)) + 1e-9
        fs = self.index.features
        labels = {i:k for k, group in enumerate(self.groups) for i in group}
        best = None
        visits = 0
        for i, f in enumerate(fs):
            for j in self.candidates(f, bound):
                if j >= i or labels[i] == labels[j]:
                    continue
                visits += 1
                if visits > 500000:
                    raise ValueError("距离候选超出预算")
                g = fs[j]
                gap = f.core.distance(g.core) - f.radius - g.radius
                if best is None or gap < best[0]:
                    best = gap, f.point
        if best is None or not 0 < best[0] <= bound:
            raise ValueError("净距不确定")
        return best


    def slot_ring(self, draw):
        """Nominal minimum copper reserve around an independent straight capsule.
        It is not a circular IPC break-out criterion or inspected plated wall."""
        if (draw.arc or draw.center is not None or draw.start==draw.end or
                draw.polarity!="D" or not draw.aperture.is_round or draw.aperture.size_x<=0):
            return None,"非独立圆刀直槽"
        axis=LineString([_xy(draw.start),_xy(draw.end)])
        radius=draw.aperture.size_x/2
        if not math.isfinite(radius) or not axis.is_valid or axis.length<=0:
            raise ValueError("槽孔轴线无效")
        ids=self.tree.query(axis)
        if len(ids)!=1:return None,"槽轴缺铜或连接不确定"
        k=ids[0];group=self.groups[k];f=self.index.features[group[0]]
        # Convex uncut pen core: maximum distance to a segment is attained
        # at one endpoint, so disk Minkowski reserve is exact.
        if len(group)==1 and f.radius and f.core.equals(f.core.convex_hull):
            gap=f.radius-max(f.core.distance(XY(_xy(draw.start))),f.core.distance(XY(_xy(draw.end))))-radius
        else:
            surface=self.surfaces[k]
            if surface.geom_type!="Polygon":return None,"临界连接，槽环需复核"
            if not Polygon(surface.exterior).covers(axis):return None,"槽轴不在连续铜外轮廓内"
            gap=surface.exterior.distance(axis)-radius
            for hole in surface.interiors:
                dist=hole.distance(axis)
                if dist<radius and all(axis.distance(XY(q))<radius for q in hole.coords):
                    continue
                if Polygon(hole).intersects(axis):
                    return None,"槽轴经过未被完整钻掉的清除区"
                gap=min(gap,dist-radius)
        if not math.isfinite(gap):raise ValueError("槽环无效")
        if gap<=0:return max(0.,gap),"槽孔边缺铜或临界相切，需复核"
        if self.approximate or (len(group)>1 and any(self.index.features[i].radius for i in group)):
            return gap,"圆边布尔运算近似，槽环需复核"
        return gap,""

    def ring(self, flash):
        """Minimum radial reserve of a round bore in the union, never a pad maximum."""
        center = XY(_xy(flash.center))
        radius = flash.aperture.size_x / 2
        # Query envelopes so that a void entirely inside the bore is allowed.
        ids = self.tree.query(center)
        if len(ids) != 1:
            return None, "孔中心缺铜或连接不确定"
        k = ids[0]
        group = self.groups[k]
        f = self.index.features[group[0]]
        if len(group) == 1 and f.radius:
            gap = f.radius - f.core.distance(center) - radius
        else:
            surface = self.surfaces[k]
            if surface.geom_type != "Polygon":
                return None, "临界连接，孔环需复核"
            if not Polygon(surface.exterior).covers(center):
                return None, "孔位缺铜"
            gap = surface.exterior.distance(center) - radius
            for hole in surface.interiors:
                distance = hole.distance(center)
                if distance < radius and all(math.dist(p, (center.x, center.y)) < radius
                                             for p in hole.coords):
                    continue
                if Polygon(hole).covers(center):
                    return None, "孔位处于清除区"
                gap = min(gap, distance-radius)
        if not math.isfinite(gap):
            raise ValueError("孔环无效")
        if gap <= 0:
            return max(0., gap), "孔边缺铜或临界相切，无法确认连续孔环"
        if self.approximate or (len(group)>1 and any(self.index.features[i].radius for i in group)):
            return gap, "圆边布尔运算近似，需复核"
        return gap, ""
