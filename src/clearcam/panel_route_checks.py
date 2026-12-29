"""Fail-closed source evidence for compensated routing. All coordinates in mm."""
from __future__ import annotations

from itertools import chain
from math import cos, hypot, isfinite, pi

import shapely as sh

from . import copper, simulate
from .macro_export import is_macro
from .model import Draw, Flash, Region, arc_points
from .panelplan import COPPER_STACK_KINDS, _segments, _source_edges
from .project import MACRO_REVIEW_ONLY


def _xy(seq):
    return [(p.x, p.y) for p in seq]


def certified_unit(board, profile):
    """Verify the whole outline, including unused strokes and true arc endpoints."""
    if board.preview_only_reason not in ("", MACRO_REVIEW_ONLY):
        raise ValueError(board.preview_only_reason)
    if profile.export_block_reason or not profile.contours or profile.arc_margin > .002:
        raise ValueError(profile.export_block_reason or "原框圆弧离散误差超过 0.002 mm")
    layer = simulate.outline_layer(board)
    if (not layer or sum(l.kind == "板框" for l in board.layers) != 1 or layer.flashes
            or layer.regions or layer.negative or any(
                d.polarity != "D" or d.arc != (d.center is not None) for d in layer.draws)):
        raise ValueError("异形刀路需要唯一、完整的正片线弧板框")
    expected = {frozenset(e) for ring in profile.contours for e in _segments(ring)}
    if _source_edges(layer) != expected:
        raise ValueError("板框有未闭合或未参与轮廓的线弧")
    unit = sh.Polygon(_xy(profile.contours[0]), [_xy(s) for s in profile.contours[1:]])
    if not unit.is_valid or not unit.area > 0:
        raise ValueError("单板或内槽自交、嵌套或没有面积")
    for layer in board.layers:
        # load_files repeats its informational empty-file notice on each layer.
        warning = next((w for w in layer.warnings
                        if not (w.startswith("已忽略 ") and " 个无图元文件" in w)), "")
        if warning or layer.negative or layer.drill_depth in ("blind", "buried", "unknown"):
            raise ValueError(f"{layer.name} 存在未核验原稿信息，不能生成刀路 {warning}")
        order = layer.verified_paint_order()
        if order is None and layer.paint_order_required():
            raise ValueError(f"{layer.name} 缺少原始曝光顺序")
    return unit


def _feature(obj, drill):
    """Over-approximate dark support. No erosion by clear exposures or aperture holes."""
    if isinstance(obj, Region):
        if drill or len(obj.contours) != 1:
            raise ValueError("无法核验多轮廓区域或钻孔区域")
        ring, = obj.contours
        if len(ring) < 4 or ring[0] != ring[-1]:
            raise ValueError("铜皮区域未闭合")
        surface = sh.Polygon(_xy(ring))
        # KiCad keyhole zones may be self-touching. Their convex hull is a
        # superset, safe even when it pessimistically fills a real cut-out.
        if not surface.is_valid:
            surface = surface.convex_hull
        if surface.area <= 0:
            raise ValueError("退化的铜皮区域")
        return surface, 0.
    ap = obj.aperture
    if drill and (not ap.is_round or is_macro(ap) or ap.size_y_or_x != ap.size_x):
        raise ValueError("钻槽不是确定的圆刀")
    if is_macro(ap):
        radius = ap.keepout_radius
        if ap.macro_geometry and not ap.macro_parameters:
            radius = ap.max_radius
        if not isinstance(obj, Flash) or not radius or radius <= 0 or not isfinite(radius):
            raise ValueError(f"D{ap.code} 自定义光圈没有已证实的铜包络")
        return sh.Point(obj.center.x, obj.center.y), radius
    if isinstance(obj, Draw) and obj.arc:
        if not obj.center or not ap.is_round or not ap.size_x > 0:
            raise ValueError("无法量测弧槽或弧线")
        a, b, c = obj.start, obj.end, obj.center
        r = hypot(a.x-c.x, a.y-c.y)
        s = hypot(b.x-c.x, b.y-c.y)
        if min(r, s) <= 0 or abs(r-s) > .01:
            raise ValueError("弧槽或弧线半径不一致")
        pts = arc_points(a, b, c, obj.clockwise)
        pts[0], pts[-1] = a, b
        return sh.LineString(_xy(pts)), ap.size_x/2 + abs(r-s) + max(r, s)*(1-cos(pi/180))
    if isinstance(obj, Flash) and ap.shape == "P" and ap.size_x > 0 and 3 <= ap.polygon_vertices <= 12:
        return sh.Point(obj.center.x, obj.center.y), ap.size_x/2
    shape = copper._shape(obj)
    return shape.core, shape.radius


def source_margins(board, unit, profile, clearance, cache):
    """Memoize only immutable source evidence for one open preview widget.

    Snapshot actual frozen primitives rather than counts or list IDs. Both
    writers re-plan without a cache. Source warnings, role, exposure order
    and profile verification have already been repeated by certified_unit.
    """
    if cache is None:
        return _measure(board, unit, profile.arc_margin, clearance)
    snapshot = (profile.contours, profile.arc_margin, clearance, tuple(
        (layer.kind, layer.file_polarity, tuple(layer.flashes), tuple(layer.draws), tuple(layer.regions))
        for layer in board.layers
        if layer.kind in COPPER_STACK_KINDS | {"顶层焊盘", "底层焊盘", "钻孔"}))
    if cache.get("source") != snapshot:
        result = _measure(board, unit, profile.arc_margin, clearance)
        cache.update(source=snapshot, margins=result)
    return cache["margins"].copy()


def _measure(board, unit, margin, clearance):
    """Minimum inward clearance to *all* edges including internal pockets.

    Any cut or new hit subsequently proved outside the unit is at least this
    far away. Rigid cell transforms preserve the bound; no sampling or cap on
    feature count. All layers participate even if not visible in the UI.
    """
    sh.prepare(unit)
    edges = sh.STRtree([sh.LineString(pair) for ring in (unit.exterior, *unit.interiors)
                       for pair in zip(ring.coords, list(ring.coords)[1:])])
    copper_min = drill_min = None
    drill_cores, drill_radii = [], []
    macro_count = 0
    sides = set()
    for layer in board.layers:
        drill = layer.kind == "钻孔"
        if not drill and layer.kind not in COPPER_STACK_KINDS | {"顶层焊盘", "底层焊盘"}:
            continue
        if not drill and layer.file_polarity not in ("", "positive"):
            raise ValueError(f"{layer.name} 负片铜层无法核验")
        cores, radii = [], []
        for obj in chain(layer.flashes, layer.draws, layer.regions):
            if obj.polarity == "C" and not drill:
                continue
            if obj.polarity != "D":
                raise ValueError(f"{layer.name} 未知或反相的钻孔/铜图元")
            try:
                core, radius = _feature(obj, drill)
            except ValueError as e:
                raise ValueError(f"{layer.name} {e}") from e
            if not isfinite(radius) or radius < 0 or core.is_empty or not core.is_valid:
                raise ValueError(f"{layer.name} 铜或钻槽无效")
            cores.append(core)
            radii.append(radius)
            macro_count += isinstance(obj, Flash) and is_macro(obj.aperture)
        if not cores:
            raise ValueError(f"{layer.name} 无正片图元")
        if not sh.covers(unit, cores).all():
            raise ValueError(f"{layer.name} 原始钻槽或铜超出真实板框，请检查错位、单位及原点")
        ids, distances = edges.query_nearest(cores, all_matches=False, return_distance=True)
        if len(distances) != len(cores):
            raise ValueError("未完成全部钻槽与铜的距离检查")
        lower = min(float(d)-radii[i] for i,d in zip(ids[0], distances)) - margin - .000003
        if not isfinite(lower) or lower < clearance:
            name = "原始钻孔/槽孔" if drill else "铜"
            raise ValueError(f"{layer.name} {name}至板边净距下界 {lower:.4f} mm 不足 {clearance:g} mm")
        if drill:
            drill_cores.extend(cores)
            drill_radii.extend(radii)
            drill_min = lower if drill_min is None else min(drill_min, lower)
        else:
            sides.add(layer.kind)
            copper_min = lower if copper_min is None else min(copper_min, lower)
    if not {"顶层线路", "底层线路"} <= sides:
        raise ValueError("无法确认顶底铜，不能核验沿边刀路")
    if drill_cores:
        # Positive edge margin isolates the original holes from the frame.
        # Check one cell, including touching slots, before instancing it.
        holes = sh.buffer(drill_cores, [(r+.000003)/cos(pi/128) for r in drill_radii], quad_segs=32)
        blank = unit.difference(sh.union_all(holes))
        if blank.is_empty or blank.geom_type != "Polygon":
            raise ValueError("原始钻孔/槽孔切断单板材料")
    return dict(copper_edge_lower_mm=copper_min, drill_edge_lower_mm=drill_min,
                source_drills_per_unit=len(drill_cores), bounded_macros_per_unit=macro_count)
