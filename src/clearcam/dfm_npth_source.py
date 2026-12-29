"""Nominal NPTH design-scope proof from explicit source drills and strict copper.
No inference about actual plating/finished hole size or manufacturing acceptance.
"""
from collections import Counter
import math
from shapely import Point,LineString,STRtree,box
from shapely.errors import GEOSException
from .dfm_company import Result,CANDIDATE
from .dfm_drill_report import review_drill_geometry,review_copper,plating,straight_slots,verified_native_slots
from .dfm_nominal import serious_warnings
from .dfm import circles
from .copper import build_copper
from .model import Flash

def _source_role(layer,obj,n):
    v=plating(layer,obj)
    if type(v) is not bool or layer.drill_depth!="through" or layer.drill_span!=(1,n):
        return False
    f=layer.file_function
    if layer.native_drill_dialect in ("kicad_mixed","kicad_single","wavecam_single"):
        if layer.native_drill_plating.get(obj.aperture.code) is not v:return False
        if v is False and layer.native_drill_function.get(obj.aperture.code)=="via":return False
        if not isinstance(obj,Flash) and not verified_native_slots(layer,n):return False
        return f==("mixedplating","1",str(n)) or f[:4]==(("plated" if v else "nonplated"),"1",str(n),("pth" if v else "npth"))
    # Standard XNC source file role. Any unsupported slot representation is
    # partial, not used to certify all source objects.
    return isinstance(obj,Flash) and f[:4]==(("plated" if v else "nonplated"),"1",str(n),("pth" if v else "npth"))

def _copper_scope(layers):
    n=len(layers)
    if n<2 or {l.copper_level for l in layers}!=set(range(1,n+1)):return False
    for l in layers:
        level=l.copper_level
        role=("top",) if level==1 else ("bot","bottom") if level==n else ("inr","inner")
        if l.file_function[:2]!=("copper",f"l{level}") or l.file_function[2:3] not in tuple((r,) for r in role) or l.file_polarity!="positive":
            return False
    return True

def inspect_npth_source(board):
    if board.preview_only_reason:return None
    copper=review_copper(board);n=len(copper);source_complete=_copper_scope(copper)
    hits=[];unknown=0;count=Counter();role_issues=0
    for l in review_drill_geometry(board):
        if l.kind!="钻孔":continue
        if l.negative or serious_warnings(l) or l.regions or l.file_polarity not in ("","positive"):
            unknown+=l.object_count;continue
        round_ok=bool(circles(l));slot_ok=bool(straight_slots(l))
        if not round_ok and not slot_ok:
            unknown+=l.object_count;continue
        for o in l.flashes+l.draws:
            v=plating(l,o);r=o.aperture.size_x/2
            if type(v) is not bool or not math.isfinite(r) or r<=0 or o.polarity!="D":
                unknown+=1;continue
            if not _source_role(l,o,n):role_issues+=1
            if isinstance(o,Flash) and round_ok:
                axis=Point(o.center.x,o.center.y);kind="round"
            elif not isinstance(o,Flash) and slot_ok:
                axis=LineString([(o.start.x,o.start.y),(o.end.x,o.end.y)]);kind="slot"
            else:
                unknown+=1;continue
            if axis.is_empty or not axis.is_valid:
                unknown+=1;continue
            hits.append((v,kind,axis,r));count[("pth" if v else "npth",kind)]+=1
    npth=[(i,h) for i,h in enumerate(hits) if h[0] is False]
    if not npth:return None
    # Prevent ambiguous overlapping source hole identities from establishing
    # an absence proof. Query axis envelopes then apply actual radii exactly.
    ambiguous=set()
    if len(hits)>30000:role_issues+=1
    else:
        try:
            tree=STRtree([h[2] for h in hits]);max_r=max(h[3] for h in hits)
            for i,(_,kind,axis,r) in npth:
                x,y,u,v=axis.bounds;pad=r+max_r+.002
                for j in tree.query(box(x-pad,y-pad,u+pad,v+pad)):
                    j=int(j)
                    if j!=i and axis.distance(hits[j][2])<=r+hits[j][3]+.002:
                        ambiguous.add(i)
        except (ValueError,GEOSException):role_issues+=1
    rows=[];layer_errors=[];minimum=None;centered_total=0;negative=0;uncertain=0;visits=0
    for l in copper:
        ix=build_copper(l)
        if ix.error:
            layer_errors.append(dict(layer=l.name,reason=ix.error));continue
        # Curved Boolean clipping is not certified for full-column positive
        # proof. Unclipped arc axes are parser bounded to <=.001 mm.
        margin=.005 if any(f.approximate for f in ix.features) else .0001
        if ix.clipped_curves:
            layer_errors.append(dict(layer=l.name,reason="curved clipping uncertainty"))
        flashes=[Point(f.flash.center.x,f.flash.center.y) for f in ix.features if f.flash is not None]
        flash_tree=STRtree(flashes)
        try:
            for i,(_,kind,axis,r) in npth:
                nearest=ix.nearest(axis)
                if nearest is None:
                    gap=None
                else:
                    gap=nearest[0]-r
                    if minimum is None or gap<minimum[0]:
                        minimum=(gap,(axis.centroid.x,axis.centroid.y))
                centered=0
                x,y,u,v=axis.bounds
                for j in flash_tree.query(box(x-.002,y-.002,u+.002,v+.002)):
                    visits+=1
                    if visits>5_000_000:raise ValueError("centered-pad query budget")
                    if axis.distance(flashes[int(j)])<=.002:centered+=1
                centered_total+=centered
                if gap is not None and gap < -margin:negative+=1
                if gap is not None and gap<=margin:uncertain+=1
                rows.append(dict(layer=l.name,kind=kind,center=[axis.centroid.x,axis.centroid.y],
                    diameter_mm=2*r,signed_gap_mm=gap,centered_pads=centered,margin_mm=margin))
        except (ValueError,GEOSException,ArithmeticError) as exc:
            layer_errors.append(dict(layer=l.name,reason=str(exc)))
    complete=bool(source_complete and not unknown and not role_issues and not ambiguous and not layer_errors
         and len(rows)==len(npth)*n and minimum is not None and not centered_total and not uncertain)
    status=CANDIDATE if centered_total or negative or ambiguous else "规则判定符合" if complete else "已实测·待补证据" if rows else "待补证据"
    return dict(status=status,counts={f"{k[0]}_{k[1]}":v for k,v in count.items()},unknown=unknown,
                role_issues=role_issues,ambiguous=len(ambiguous),copper_scope=source_complete,
                layer_errors=layer_errors,rows=rows,min_gap=minimum[0] if minimum else None,
                point=minimum[1] if minimum else None,centered_total=centered_total,negative=negative,uncertain=uncertain)

def npth_source_result(board):
    a=inspect_npth_source(board)
    if a is None:return None
    c=a["counts"];g=a["min_gap"]
    note=(f"源孔属性明确 PTH 圆孔 {c.get('pth_round',0)}、槽孔 {c.get('pth_slot',0)}；"
          f"NPTH 圆孔 {c.get('npth_round',0)}、槽孔 {c.get('npth_slot',0)}；未知 {a['unknown']}，源层跨度/属性不足 {a['role_issues']}；"
          f"孔位冲突 {a['ambiguous']}。各独立铜层 NPTH 孔缘最小名义净距 "
          +(f"{max(0,g):.3f} mm" if g is not None else "未测")
          +f"；同心剩余铜闪光 {a['centered_total']}，临界/交叠 {a['uncertain']}；铜层不完整 {len(a['layer_errors'])}。"
          "仅审已载入的明确设计孔角色、名义几何与铜焊盘；不代表实际镀性、成品孔或成品检验。")
    return Result(a["status"],note,tuple(a["point"]) if a["point"] else None,
                  f"{max(0,g):.3f} mm" if g is not None else None,"NPTH 下不应有铜层 Pad")
