"""Ordered positive copper in mm. Surviving features form an implicit union."""
from dataclasses import dataclass, replace
from itertools import chain
import math

from shapely import LineString, Point as XY, Polygon, STRtree, box
from shapely.errors import GEOSException
from shapely.geometry.base import BaseGeometry

from .model import Draw, Flash, Layer, Point, Region

# Maximum chord sagitta for a circular boundary needed in a Boolean operation.
CHORD_MM = 0.0001


def _xy(p):
    if not all(map(math.isfinite, (p.x, p.y))):
        raise ValueError("坐标无效")
    return p.x, p.y


def _axis(a, b):
    return XY(a) if a == b else LineString([a, b])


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


def _shape(obj):
    if isinstance(obj, Region):
        if len(obj.contours) != 1:
            raise ValueError("不支持多轮廓区域")
        ring = obj.contours[0]
        if len(ring) < 4 or ring[0] != ring[-1]:
            raise ValueError("区域未闭合")
        polygon = Polygon(list(map(_xy, ring)))
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError("区域无效")
        return Feature(polygon, 0., ring[0])

    ap = obj.aperture
    w, h = ap.size_x, ap.size_y_or_x
    if (ap.hole or ap.macro_name or ap.macro_geometry or ap.macro_parameters
            or not all(map(math.isfinite, (w, h, ap.rotation))) or min(w, h) <= 0):
        raise ValueError("含孔、宏或无效光圈")
    if isinstance(obj, Draw):
        if obj.arc or obj.center is not None or ap.shape != "C" or w != h:
            raise ValueError("仅支持圆刀直线走线")
        a, b = _xy(obj.start), _xy(obj.end)
        return Feature(_axis(a, b), w/2, Point((a[0]+b[0])/2, (a[1]+b[1])/2))
    if not isinstance(obj, Flash):
        raise ValueError("未知图元")
    x, y = _xy(obj.center)
    if ap.shape == "C" and w == h:
        return Feature(XY(x, y), w/2, obj.center)
    theta = math.radians(ap.rotation)
    c, s = math.cos(theta), math.sin(theta)

    def rotate(u, v):
        return x + c*u - s*v, y + s*u + c*v

    if ap.shape in ("O", "OBROUND"):
        dx, dy = max(w-h, 0)/2, max(h-w, 0)/2
        return Feature(_axis(rotate(-dx, -dy), rotate(dx, dy)), min(w, h)/2, obj.center)
    if ap.shape in ("R", "RECT"):
        corners = [rotate(i*w/2, j*h/2) for i, j in ((1,1), (-1,1), (-1,-1), (1,-1))]
        polygon = Polygon(corners)
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError("矩形退化")
        return Feature(polygon, 0., obj.center)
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


def build_copper(layer: Layer) -> CopperIndex:
    """Subtract only later clears from each dark source. Repaints stay intact."""
    try:
        if layer.kind.endswith("线路") and layer.file_polarity not in ("", "positive"):
            raise ValueError("铜层文件极性不支持")
        if layer.negative or layer.warnings:
            raise ValueError("负片或解析警告")
        dark, clear = [], []
        for i, obj in enumerate(_ordered(layer)):
            if obj.polarity not in ("D", "C"):
                raise ValueError("未知极性")
            shape = _shape(obj)
            if isinstance(obj, Flash):
                shape = replace(shape, flash=obj)
            (dark if obj.polarity == "D" else clear).append((i, shape))
        if not dark:
            return CopperIndex()
        if not clear:
            return CopperIndex(f for _, f in dark)

        masks = [f.surface() for _, f in clear]
        tree = STRtree(masks)
        result = []
        for i, f in dark:
            x, y, u, v = f.core.bounds
            r = f.radius
            envelope = box(x-r, y-r, u+r, v+r)
            shape = None
            approx = False
            for j in sorted(tree.query(envelope)):
                k, mask = clear[j]
                if k <= i or f.core.distance(mask.core) > r + mask.radius:
                    continue
                if shape is None:
                    shape = f.surface()
                shape = shape.difference(masks[j])
                approx |= bool(r or mask.radius)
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
        index.clipped_curves = any(f.radius for _, f in dark + clear)
        return index
    except (ValueError, ArithmeticError, GEOSException) as exc:
        return CopperIndex(error=f"{layer.name}：{exc}")


def edge_minimum(outline, indexes):
    """Signed legacy axis margin. A crossing polygon has zero separation."""
    import shapely

    loops, edges, closure = outline
    sources = []
    for name, index in indexes:
        if index.error:
            return None, index.error
        sources.extend((name, f) for f in index.features)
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
        if any(f.approximate for _, f in sources):
            note += f"圆边裁剪为近似值，目标弦高 {CHORD_MM} mm。"
        return best, note
    except (GEOSException, ValueError, ArithmeticError):
        return None, "板框几何运算失败"


class Components:
    """Connected sets of remaining exposures. Exact disk offsets for uncut pens."""

    def __init__(self, index):
        from shapely import union_all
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
                    if gap <= 1e-10:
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
