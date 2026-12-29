"""Compensated contour routing in mm. No rectangular surrogate for a unit.

The desired laminate is the union of all real units, tabs and rails. Tool
centres follow the boundary of its round dilation. Internal pockets get
additional passes. Acceptance uses the swept tool and drilled laminate.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, cos, floor, isfinite, pi

import shapely as sh
from shapely.affinity import affine_transform
from shapely.errors import GEOSException

from .model import Point
from .panel_edge_bridge import EdgeBridge, make_bridge
from .panelplan import (MAX_BUILD_OBJECTS, MODES, PanelPlan, _irregular_bridge_preview,
                        _mouse_bite_overlap, _rail_features, cell_transform)
from .panel_route_checks import certified_unit, source_margins

GRID = .000001   # Gerber and drill writer precision
QUAD = 32
TOL = .005       # maximum excess stock outside tab/rail shoulders
MAX_SEGMENTS = 100_000


@dataclass(frozen=True, slots=True)
class RouteProof:
    # Actual routed outer perimeter and pockets, before the additional NPTH.
    contours: tuple[tuple[Point, ...], ...]
    measures: dict
    edge_bridges: tuple[EdgeBridge, ...] = ()


def _rounded(points):
    return [Point(round(a.x, 6), round(a.y, 6)) for a in points]


def _frame(p, array):
    x, y, u, v = array
    w = p.rail_width
    l = x - (p.gap_x + w)*p.rail_left
    b = y - (p.gap_y + w)*p.rail_bottom
    r = u + (p.gap_x + w)*p.rail_right
    t = v + (p.gap_y + w)*p.rail_top
    low, high = (b+w if p.rail_bottom else y), (t-w if p.rail_top else v)
    specs = [(p.rail_bottom, False, (l,b,r,b+w)),
             (p.rail_top, False, (l,t-w,r,t)),
             (p.rail_left, True, (l,low,l+w,high)),
             (p.rail_right, True, (r-w,low,r,high))]
    rails, tooling, marks = [], [], []
    count = sum(enabled for enabled, *_ in specs)
    for enabled, vertical, bounds in specs:
        if enabled:
            a, c, d, e = bounds
            line = (a+d)/2 if vertical else (c+e)/2
            _rail_features(p, vertical, y if vertical else x, v if vertical else u, line,
                           [], tooling, marks, count == 2 and not rails, bool(len(rails)%2))
            rails.append(bounds)
    return rails, _rounded(tooling), _rounded(marks)


def _paths(offset, radius):
    """Contour + parallel clearing passes through the safe centre domain.

    A point in a pocket farther than r from its boundary must be within
    r of a scan line clipped to that pocket (pitch <= 1.5 r). Narrow
    channels already cleared by the boundary sweeps need no raster.
    """
    paths = []
    segments = 0

    def add(line):
        nonlocal segments
        line = sh.set_precision(sh.LineString(line.coords), GRID)
        if line.is_empty:
            return
        segments += len(line.coords)-1
        if segments > MAX_SEGMENTS:
            raise ValueError("异形锣槽超过十万段，请减小阵列或加大刀径")
        paths.append(line)

    add(offset.exterior)
    # A recess opening into a narrow channel can shed a loose island OUTSIDE
    # the perimeter, even with no loose stock in the internal pockets.
    outside = _outside_scrap(paths[0], paths[:1], radius)
    for part in outside:
        # All points of the island are at least r from the contour. Extend
        # scan lines by 0.65r into already cleared space for a clean overlap.
        clearing = part.buffer(radius*.65, quad_segs=QUAD)
        l,b,r,t = part.bounds
        n = max(1, ceil((t-b)/radius))
        if n > MAX_SEGMENTS:
            raise ValueError("外缘废料清槽行数过多")
        for i in range(n):
            y = b+(i+.5)*(t-b)/n
            for line in sh.get_parts(clearing.intersection(sh.LineString([(l-radius,y),(r+radius,y)]))):
                if line.geom_type == "LineString" and line.length > GRID:
                    add(line)
    exterior_passes = len(paths)
    if outside and _outside_scrap(paths[0], paths, radius):
        raise ValueError("外缘切除后仍有游离废料，请调整刀径或间距")
    for ring in offset.interiors:
        add(ring)
        pocket = sh.Polygon(ring)
        deep = pocket.buffer(-radius*.94, quad_segs=QUAD)
        if deep.is_empty:
            continue
        l, b, r, t = pocket.bounds
        _, bottom, _, top = deep.bounds
        n = max(1, ceil((top-bottom)/(1.5*radius)))
        if n > MAX_SEGMENTS:
            raise ValueError("清槽行数过多")
        for i in range(n):
            y = bottom + (i+.5)*(top-bottom)/n
            scan = sh.LineString([(l-1,y), (r+1,y)])
            for line in sh.get_parts(pocket.intersection(scan)):
                if line.geom_type == "LineString" and line.length > GRID:
                    add(line)
    return paths, exterior_passes-1


def _outside_scrap(perimeter, paths, radius):
    """Return disconnected scrap in the surrounding stock, excluding the frame."""
    l,b,r,t = perimeter.bounds
    pad = 3*radius
    stock = sh.box(l-pad,b-pad,r+pad,t+pad)
    waste = stock.difference(sh.Polygon(perimeter))
    waste = waste.difference(sh.union_all(sh.buffer(paths, radius, quad_segs=QUAD)))
    return [p for p in sh.get_parts(waste) if p.area > 1e-7 and p.disjoint(stock.boundary)]


def _tab_shape(tab):
    return tab.shape if isinstance(tab, EdgeBridge) else sh.box(*tab)


def _cut(target, rails, tabs, radius, guard):
    offset = target.buffer(radius+guard, quad_segs=QUAD)
    if not offset.is_valid or offset.geom_type != "Polygon":
        raise ValueError("刀具偏置后轮廓断开或自交")
    if len(offset.interiors) != len(target.interiors):
        raise ValueError("刀具无法通过内槽或桥间通道，请加宽间隙或减小刀径")
    if max(map(abs, offset.bounds)) >= 9999.999999:
        raise ValueError("偏置刀路坐标超出 Gerber 4.6 范围")
    paths, exterior_passes = _paths(offset, radius)
    tracks = sh.MultiLineString(paths)
    if tracks.is_empty or not tracks.is_valid:
        raise ValueError("刀路为空或退化")
    # The distance to the actual polylines includes round end caps. Do not
    # rely on the inscribed polygon of a tessellated swept disk for clearance.
    allowance = tracks.distance(target) - radius
    if allowance < -GRID or not isfinite(allowance):
        raise ValueError("锣刀扫掠进入原板或连接桥")
    sweep = sh.union_all(sh.buffer(paths, radius, quad_segs=QUAD))
    # The outside of the exterior pass is offcut. Anything inside its
    # centreline must either be retained or demonstrably removed.
    material = sh.Polygon(paths[0]).difference(sweep)
    if material.is_empty or not material.is_valid or material.geom_type != "Polygon":
        raise ValueError("切削后存在散板或未清除的独立废料")
    lost = target.difference(material).area
    if lost > 1.e-6:
        raise ValueError("刀扫侵入保留材料")
    extra = material.difference(target.buffer(TOL, quad_segs=QUAD))
    if not extra.is_empty:
        # Only intended tab shoulders and the inner joints of perpendicular
        # rails can retain a cutter-radius fillet. Never round away a source
        # re-entrant corner or silently delete a small internal slot.
        if tabs:
            extra = extra.difference(sh.union_all(
                [_tab_shape(tab).buffer(radius+guard+TOL, join_style="mitre") for tab in tabs]))
        if rails and not extra.is_empty:
            frame = sh.union_all([sh.box(*rail) for rail in rails])
            extra = extra.difference(frame.buffer(radius+guard).buffer(-radius+TOL))
        if extra.area > 1.e-6:
            raise ValueError("凹角、内槽或间隙有刀具不可达的余料，请核对原框或减小刀径")
    cuts = []
    for path in paths:
        pts = [Point(x,y) for x,y in path.coords]
        cuts.extend((a,b,"route") for a,b in zip(pts,pts[1:]) if a != b)
    return cuts, material, paths, dict(
        offset_paths=1+len(offset.interiors), exterior_clearing_passes=exterior_passes,
        pocket_passes=len(paths)-1-len(offset.interiors)-exterior_passes,
        cut_segments=len(cuts), centreline_mm=tracks.length, sweep_mm2=sweep.area,
        tool_to_nominal_min_mm=allowance, removed_from_target_mm2=lost,
        residual_outside_allowances_mm2=extra.area, retained_before_npth_mm2=material.area,
        excess_with_fillets_mm2=material.area-target.area)


def _drill(p, units, rails, lanes, tooling, marks, bites, paths, material, edge_bridges=()):
    holes = bites + tooling
    radii = [p.mouse_bite_diameter/2]*len(bites) + [p.tooling_hole_diameter/2]*len(tooling)
    mask = (p.fiducial_diameter+p.fiducial_mask_opening)/2
    radii.extend([mask]*len(marks))
    pts = [sh.Point(pt.x, pt.y) for pt in holes+marks]
    gap, tool_gap = None, None
    if pts:
        tree = sh.STRtree(pts)
        path_index = sh.STRtree(paths)
        largest = max(radii)
        for i, pt in enumerate(pts):
            for j in tree.query(pt, predicate="dwithin", distance=radii[i]+largest+.3):
                if i >= j:
                    continue
                d = pt.distance(pts[j])-radii[i]-radii[j]
                if d < (.1 if j < len(bites) else .3)-2*GRID:
                    raise ValueError("邮票孔、定位孔或 Mark 互相干涉")
                gap = d if gap is None else min(gap,d)
            d = pt.distance(paths[path_index.nearest(pt)])-radii[i]-p.router_bit_diameter/2
            if d < (.1 if i < len(bites) else .3)-2*GRID:
                raise ValueError("邮票孔、定位孔或 Mark 与刀扫净距不足")
            if i < len(bites):
                tool_gap = d if tool_gap is None else min(tool_gap,d)
        board_gaps = sh.distance(sh.union_all(units), pts) - radii
        if min(board_gaps) < -2*GRID:
            raise ValueError("新增孔或 Mark 进入单板")
        if not sh.covers(material, pts).all():
            raise ValueError("孔或 Mark 没有落在保留材料内")
    drilled = material
    if holes:
        disks = sh.buffer(pts[:len(holes)], radii[:len(holes)], quad_segs=QUAD)
        drilled = material.difference(sh.union_all(disks))
        if drilled.is_empty or not drilled.is_valid or drilled.geom_type != "Polygon":
            raise ValueError("新增钻孔后材料不再连通")
    # Physical strip between two adjacent holes, crossing BOTH interfaces.
    # The 0.04 mm extension is inside the separately proven source clearance.
    webs, breaks = [], []
    web = min(.08, p.mouse_bite_spacing-p.mouse_bite_diameter-.00001)
    if edge_bridges:
        # Even a tilted contact stays inside the certified drill-free band.
        # hypot(.04, width/2) < clearance at the minimum 0.05 mm setting.
        web = min(web, p.route_clearance)
    for lane in lanes:
        for centre in lane.centers:
            a = lane.start-.04
            b = lane.start+lane.gap+.04
            m = lane.origin+centre+(.5*p.mouse_bite_spacing if p.mouse_bite_count%2 else 0)
            witness = (sh.box(a,m-web/2,b,m+web/2) if lane.axis == "X"
                       else sh.box(m-web/2,a,m+web/2,b))
            if not drilled.covers(witness):
                raise ValueError("连接桥未保留贯通的实材")
            webs.append(witness)
            # Slice through the centre of this gap, including its fillets.
            # If the resulting pieces do not match the original islands,
            # another web exists or a unit/rail is cut through.
            mid = lane.start+lane.gap/2
            along = lane.origin+centre
            half = lane.width/2+p.router_bit_diameter/2+TOL
            breaks.append(sh.box(mid-.01,along-half,mid+.01,along+half) if lane.axis=="X"
                          else sh.box(along-half,mid-.01,along+half,mid+.01))
    frame = sh.union_all([sh.box(*bounds) for bounds in rails])
    expected = units + list(sh.get_parts(frame))
    for tab in edge_bridges:
        witness, section = tab.web(web), tab.split()
        if not drilled.covers(witness) or any(not section.disjoint(body) for body in expected):
            raise ValueError("曲斜边桥未保留贯通实材或去桥截面碰板")
        webs.append(witness)
        breaks.append(section)
    parts = list(sh.get_parts(drilled.difference(sh.union_all(breaks))))
    if len(parts) != len(expected):
        raise ValueError("去除连接桥后剩余材料分区不符，存在非预期连接或碎片")
    index = sh.STRtree(parts)
    owners = []
    for region in expected:
        ids = index.query(region, predicate="intersects")
        if len(ids) != 1:
            raise ValueError("去桥后单板或工艺边分裂")
        owners.append(int(ids[0]))
    if len(set(owners)) != len(expected):
        raise ValueError("去桥后仍有单板或工艺边相连")
    return dict(components_after_tab_break=len(parts), bridges_proved=len(webs), web_witness_width_mm=web, connected_components=1,
                npth_to_cutter_min_mm=tool_gap, nearby_hole_or_mask_gap_mm=gap,
                retained_after_added_npth_mm2=drilled.area)


def contour_plan(board, p, profile, cells, array, pitch, overrides, preview_cache):
    try:
        return _plan(board, p, profile, cells, array, pitch, overrides, preview_cache)
    except (GEOSException, ArithmeticError) as exc:
        raise ValueError("真实轮廓几何运算失败，未生成刀路") from exc


def _plan(board, p, profile, cells, array, pitch, overrides, preview_cache):
    count = len(cells)
    if (board.object_count*count > MAX_BUILD_OBJECTS
            or sum(map(len, profile.contours))*count > MAX_SEGMENTS):
        raise ValueError("异形板图元或轮廓段数超限，请减小阵列")
    if not p.mouse_bite:
        raise ValueError("异形沿边锣槽需启用邮票孔连接桥")
    if not .05 <= p.route_clearance <= 10 or p.mouse_bite_spacing-p.mouse_bite_diameter < .1-1e-8:
        raise ValueError("复核净距须在 0.05–10 mm，邮票孔间实材至少 0.10 mm")
    if (p.mouse_bite_diameter < GRID or
            any(0 < d < GRID for d in (p.tooling_hole_diameter, p.fiducial_diameter))):
        raise ValueError("孔或 Mark 小于写出精度")
    if not .1 <= p.router_bit_diameter <= 10 or max(p.gap_x,p.gap_y)>50:
        raise ValueError("异形刀径或板间隙超限")
    if not isinstance(p.groups, int) or not 1 <= p.groups <= 10:
        raise ValueError("每边连接桥组数须为 1 至 10")
    unit = certified_unit(board, profile)
    radius = p.router_bit_diameter/2
    # Reserve for source chord sagitta, GEOS round-join tessellation and XY quantisation.
    guard = profile.arc_margin + 2.5*radius*(1-cos(pi/(4*QUAD))) + 5*GRID
    for axis, size, needed in (("X", p.gap_x, p.cols>1 or p.rail_left or p.rail_right),
                               ("Y", p.gap_y, p.rows>1 or p.rail_top or p.rail_bottom)):
        if needed and size <= 2*(radius+guard)+GRID:
            raise ValueError(f"{axis} 向真实板边与刀具补偿空间不足，请增大间隙或减小刀径")
    # Check unmodified source geometry on its own, so a tab shoulder
    # allowance cannot conceal an unreachable notch or a small internal hole.
    closed = unit.buffer(radius+guard, quad_segs=QUAD).buffer(-radius, quad_segs=QUAD)
    if (closed.geom_type != "Polygon" or len(closed.interiors) != len(unit.interiors)
            or closed.difference(unit.buffer(TOL, quad_segs=QUAD)).area > 1.e-6):
        raise ValueError("原板凹角或内槽的刀具半径过大，不能保留真实轮廓")
    lanes, _, missing = _irregular_bridge_preview(
        profile,p,cells,array,pitch,MODES[p.separation],overrides,rails=True,guard=guard+GRID)
    if (missing and not p.edge_picks) or set(overrides)-{s.key for s in lanes}:
        raise ValueError("单板或工艺边没有足够的共同直边，请减少孔数或组数")
    tabs = [lane.box(m) for lane in lanes for m in lane.centers]
    bites = _rounded(q for lane in lanes for m in lane.centers for q in lane.hole_points(p,m))
    rails, tooling, marks = _frame(p, array)
    units = []
    for dx, dy, alt in cells:
        sx, sy, ox, oy = cell_transform(unit.bounds, dx, dy, alt, p.alternate)
        units.append(affine_transform(unit, [sx,0,0,sy,ox,oy]))
    edge_bridges = tuple(make_bridge(board,profile,p,array,pitch,cells,units,rails,pick,guard)
                         for pick in p.edge_picks)
    if edge_bridges:
        nearby = sh.STRtree([_tab_shape(t) for t in tabs] + [t.shape for t in edge_bridges])
        for bridge in edge_bridges:
            if len(nearby.query(bridge.shape,predicate="dwithin",
                                distance=p.router_bit_diameter+2*guard)) != 1:
                raise ValueError("两桥之间没有足够的落刀空间")
            tabs.append(bridge)
            bites.extend(bridge.holes)
    if len(bites) > 100_000 or len(tabs)>4000:
        raise ValueError("异形板连接桥或邮票孔过多，请减小阵列")
    if error := _mouse_bite_overlap(board,unit.bounds,cells,p,bites):
        raise ValueError(error)
    measures = source_margins(board,unit,profile,p.route_clearance,preview_cache)
    if missing:
        # A skewed array can lack several automatic lanes. Keep only local
        # picks in this preview. No paths, tabs, holes or export permission.
        bounds = tuple(map(float,sh.total_bounds(units+[sh.box(*r) for r in rails])))
        reason = f"待选曲斜边桥还缺 {missing} 段，未验证整体连通和刀扫，不能导出"
        return PanelPlan(unit.bounds,cells,array,bounds,rails,[],0,[],p.mouse_bite_diameter,
                         [],0,[],0,[],pitch,profile,["橙色为待核验接点，仅供选位"],p.alternate,
                         count*unit.area/sh.box(*bounds).area,board.object_count*count,reason,
                         pending_edge_bridges=edge_bridges)
    target = sh.union_all(units + [_tab_shape(t) for t in tabs+rails], grid_size=GRID)
    if not target.is_valid or target.geom_type != "Polygon":
        raise ValueError("原板、连接桥和工艺边未连成整板")
    cuts, material, paths, cut_metrics = _cut(target,rails,tabs,radius,guard)
    measures.update(cut_metrics)
    if measures["tool_to_nominal_min_mm"] < profile.arc_margin-2*GRID:
        raise ValueError("真实圆弧与刀扫间余量不足")
    if p.feature_moves:
        from .panel_features import apply_feature_moves
        tooling, marks = apply_feature_moves(board,p,unit.bounds,cells,rails,tooling,marks,bites,cuts)
    measures.update(_drill(p,units,rails,lanes,tooling,marks,bites,paths,material,edge_bridges))
    rail_tabs = sum(len(lane.centers) for lane in lanes
                    if lane.seam in (0,p.cols if lane.axis == "X" else p.rows))
    if edge_bridges:
        rail_tabs += sum(t.key[1] in (0,p.cols if t.key[0]=="X" else p.rows) for t in edge_bridges)
        measures["edge_bridges"] = [t.evidence() for t in edge_bridges]
    measures.update(rail_bridges=rail_tabs, board_bridges=len(tabs)-rail_tabs,
                    arc_bound_mm=profile.arc_margin, offset_guard_mm=guard,
                    clearance_required_mm=p.route_clearance, nominal_mm2=target.area,
                    tool_diameter_mm=2*radius, excess_tolerance_mm=TOL)
    contours = tuple(tuple(Point(x,y) for x,y in ring.coords[:-1])
                     for ring in (material.exterior, *material.interiors))
    estimate = board.object_count*count+len(cuts)+len(bites)+len(tooling)+2*len(marks)+len(contours[0])
    if estimate > MAX_BUILD_OBJECTS:
        raise ValueError("异形板完整构建超过图元限制")
    full_block = board.preview_only_reason
    if p.alternate in {"flip_x","flip_y","column","row"} and any(l.kind=="内层线路" for l in board.layers):
        full_block = "多层板禁止换面导出"
    copper_min = floor(measures["copper_edge_lower_mm"]*1000)/1000
    warnings = [f"真实轮廓补偿，含工艺边桥 {rail_tabs} 组。铜净距下界 {copper_min:.3f} mm。",
                "外框为保留外缘，锣槽含外缘刀心及清槽。勿重复切割。须复核进退刀、内角与连接强度。"]
    if p.feature_moves:
        from .panel_features import feature_notes
        warnings.extend(feature_notes(p))
    labels = {"slope": "斜边","line": "直边","arc": "圆弧"}
    for e in edge_bridges:
        axis,seam,idx = e.key
        warnings.append(f"曲斜桥 {axis}/{seam}/{idx} 位置 {e.at:.3f} mm，"
                        f"接点 {labels[e.kinds[0]]} / {labels[e.kinds[1]]}，相对法向偏差 {e.normal_error:.1f}°")
    l,b,r,t = material.bounds
    return PanelPlan(unit.bounds,cells,array,material.bounds,rails,cuts,2*radius,bites,p.mouse_bite_diameter,
                     tooling,p.tooling_hole_diameter,marks,p.fiducial_diameter,tabs,pitch,profile,warnings,
                     p.alternate,count*unit.area/((r-l)*(t-b)),estimate,full_block,
                     fiducial_mask_diameter=(p.fiducial_diameter+p.fiducial_mask_opening if marks else 0),
                     bridge_lanes=lanes,route_proof=RouteProof(contours, measures, edge_bridges))
