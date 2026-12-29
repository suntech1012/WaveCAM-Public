"""Validated, rail-local edits of process features; same planner for preview/export."""
from math import hypot, isfinite
import shapely as sh
from .model import Point
from .panelplan import COPPER_STACK_KINDS, cell_transform, EPS

CLEARANCE = .30
PAIR_GAP = .40

def apply_feature_moves(board, p, unit, cells, rails, tooling, marks, bites, cuts):
    """Keep counts and rail ownership. Reject every unsafe edit atomically.

    Coordinates are quantized as the Gerber/Excellon writer does. The existing
    contour proof will independently re-check the finished material afterwards.
    """
    if not p.feature_moves:
        return tooling, marks
    if p.separation == "none" or not rails:
        raise ValueError("未启用工艺边，不能移动定位孔或 Mark")
    if type(p.feature_moves) is not tuple or len(p.feature_moves) > 32:
        raise ValueError("工艺边特征选位格式错误")
    kinds = {"tooling": (list(tooling), p.tooling_hole_diameter/2),
             "mark": (list(marks), (p.fiducial_diameter+p.fiducial_mask_opening)/2)}
    seen = set()
    moved = []
    for entry in p.feature_moves:
        if not isinstance(entry,tuple) or len(entry)!=4:
            raise ValueError("工艺边特征选位格式错误")
        kind,idx,x,y = entry
        if (type(kind) is not str or kind not in kinds or type(idx) is not int or
                any(type(v) not in (int,float) or not isfinite(v) or abs(v)>=9999.9999995 for v in (x,y))):
            raise ValueError("工艺边特征坐标无效")
        values, radius = kinds[kind]
        if not 0<=idx<len(values) or (kind,idx) in seen or radius<=0:
            raise ValueError("工艺边选位与当前孔/Mark不匹配，请恢复自动位置")
        seen.add((kind,idx))
        original=values[idx]
        candidate=Point(round(x,6),round(y,6))
        def inside(point, rail, margin):
            l,b,r,t=rail
            return l+margin-EPS <= point.x <= r-margin+EPS and b+margin-EPS <= point.y <= t-margin+EPS
        # A feature cannot be moved to another rail or to a bridge / cutout.
        owners=[r for r in rails if inside(original,r,radius+CLEARANCE)]
        if not any(inside(candidate,r,radius+CLEARANCE) for r in owners):
            raise ValueError("请在原工艺边内放置，距边缘最少保留 0.30 mm")
        values[idx]=candidate
        moved.append((kind,idx,candidate,radius))
    all_features=[(kind,i,pt,rad) for kind,(points,rad) in kinds.items() for i,pt in enumerate(points)]
    all_features.extend(("bite",i,pt,p.mouse_bite_diameter/2) for i,pt in enumerate(bites))
    route=[(sh.LineString([(a.x,a.y),(b.x,b.y)]),p.router_bit_diameter/2 if mode=="route" else 0)
           for a,b,mode in cuts]
    # All new-feature pairs, generated cutter and V-score. V-score reserve
    # follows the existing nominal clearance; tool width is not inferred.
    for kind,idx,pt,rad in moved:
        for other,j,q,rr in all_features:
            if (kind,idx)!=(other,j) and hypot(pt.x-q.x,pt.y-q.y)<rad+rr+PAIR_GAP-EPS:
                raise ValueError("与其他定位孔、Mark 或邮票孔的净距不足")
        a=sh.Point(pt.x,pt.y)
        if any(a.distance(line)<rad+r+CLEARANCE-EPS for line,r in route):
            raise ValueError("与锣槽刀扫或 V 割线净距不足")
    # Compare the source copper, mask openings and drill envelopes against
    # every repeated cell using inverse rigid transforms. Features wholly
    # contained in the nominal source rectangle with adequate margin cannot
    # intersect a protected disk contained in a rail. Unknown bounds fail.
    from .panel_route_checks import _feature
    from itertools import chain
    check_kinds=COPPER_STACK_KINDS|{"顶层焊盘","底层焊盘","顶层阻焊","底层阻焊","钻孔"}
    local=[]
    for _,_,pt,rad in moved:
        for dx,dy,alt in cells:
            sx,sy,ox,oy=cell_transform(unit,dx,dy,alt,p.alternate)
            local.append((sh.Point(sx*(pt.x-ox),sy*(pt.y-oy)),rad))
    l,b,r,t=unit
    clearance=max(CLEARANCE,p.route_clearance)
    rectangle=sh.box(l,b,r,t)
    nearby_inside=[(q,rad) for q,rad in local if rectangle.distance(q)-rad < clearance-EPS]
    for layer in board.layers:
        if layer.kind not in check_kinds:
            continue
        drill=layer.kind=="钻孔"
        if layer.negative:
            raise ValueError(f"{layer.name} 负片图形无法核验工艺边移动")
        for obj in chain(layer.flashes,layer.draws,layer.regions):
            if obj.polarity=="C" and not drill:
                continue
            if obj.polarity!="D":
                raise ValueError(f"{layer.name} 曝光或钻孔极性未知")
            core,radius=_feature(obj,drill)
            if not isfinite(radius) or radius<0 or core.is_empty or not core.is_valid:
                raise ValueError(f"{layer.name} 几何无法核验")
            a,c,d,e=core.bounds
            contained=(l+radius<=a and b+radius<=c and d<=r-radius and e<=t-radius)
            for q,rad in nearby_inside if contained else local:
                if core.distance(q)<radius+rad+clearance-EPS:
                    raise ValueError(f"与原始铜、阻焊开窗或钻槽净距不足：{layer.name}")
    return kinds["tooling"][0],kinds["mark"][0]


def feature_notes(p):
    return [f"手动{'定位孔' if kind=='tooling' else 'Mark'} {idx+1}: X{x:.3f} / Y{y:.3f} mm"
            for kind,idx,x,y in p.feature_moves]
