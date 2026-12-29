"""Table 9 slot-to-DIP pad clearance; fixture and roles are independent evidence."""
import math
from collections import defaultdict
from shapely import Point, STRtree, box
from .dfm_company import Result,CANDIDATE
from .dfm_drill_report import straight_slots,plating
from .dfm_nominal import serious_warnings
from .dfm_focus import xy,_surface
from .dfm import circles
from .model import Flash

SLOT_KEYS={"wave_slot_pad_gap"}

def _point(obj):
    if isinstance(obj,Flash):return (obj.center.x,obj.center.y)
    return ((obj.start.x+obj.end.x)/2,(obj.start.y+obj.end.y)/2)

def slot_clearance(snapshot,board,e,limit,wave_side=None):
    declarations=defaultdict(list)
    for h in e.get("holes",[]):
        declarations[xy(h["xy"])].append(h)
    process=e.get("process",{})
    coverage=e.get("coverage",{})
    raw_shielded=process.get("shielded_slots",[])
    if not isinstance(raw_shielded,list):raise ValueError("遮蔽槽坐标必须是列表")
    shielded={xy(p) for p in raw_shielded}
    slots=[];bores=[];unknown=0
    identified=set();expected_dip=0
    complete=(wave_side in ("top","bottom") and coverage.get("holes") is True and
              coverage.get("shielded_slots") is True and "shielded_slots" in process and
              len(shielded)==len(raw_shielded))
    for layer in board.layers:
        if layer.kind!="钻孔":continue
        if layer.negative or serious_warnings(layer) or layer.file_polarity not in ("","positive"):
            unknown+=layer.object_count;continue
        if circles(layer):objects=layer.flashes
        elif straight_slots(layer):objects=layer.draws
        else:
            unknown+=layer.object_count;continue
        if not (layer.reported_drill_through or layer.drill_depth=="through"):
            complete=False
        for obj in objects:
            pos=_point(obj)
            mat=declarations.get(pos,[])
            role=obj.aperture.pad_function.upper()
            conflict=len(mat)>1 or len(mat)==1 and mat[0].get("role") not in ("","dip","via","npth","slot")
            exact_dip=(role=="COMPONENTDRILL" and not mat or len(mat)==1 and mat[0].get("role")=="dip" and role in ("","COMPONENTDRILL"))
            excluded=role=="VIADRILL" or len(mat)==1 and mat[0].get("role") in ("via","npth","slot")
            surface=_surface(obj)
            v=plating(layer,obj)
            declared=mat[0].get("role") if len(mat)==1 else None
            if (pos in identified or declared not in ("dip","via","npth","slot") or
                    conflict or v is None or (declared in ("dip","via") and v is not True) or
                    (declared=="npth" and v is not False) or
                    (declared=="slot" and isinstance(obj,Flash)) or
                    (declared=="dip" and not exact_dip)):
                complete=False
            identified.add(pos)
            if exact_dip and v is True:expected_dip+=1
            if not isinstance(obj,Flash):
                slots.append((surface,pos,exact_dip))
            if v is True and not excluded and not conflict:
                bores.append((surface,pos,exact_dip))
    if unknown or set(declarations)!=identified or not identified:complete=False
    slot_positions={p for _,p,_ in slots}
    if not shielded<=slot_positions or any(p in shielded and own for _,p,own in slots):complete=False
    if complete and not shielded:
        return Result("条件不适用","已确认完整钻孔角色及实际波峰焊治具：没有遮蔽槽孔。",None,"0 个遮蔽槽孔",f"≥{limit:g} mm")
    if not slots:return None
    measurements=[];bad=[];mapped=0
    exact_measurements=[];bound_error=None
    sides=(wave_side,) if wave_side in ("top","bottom") else ("top","bottom")
    for side in sides:
        copper=snapshot.face(side,"线路")
        entries=[(g,o) for g,o in copper.shapes if isinstance(o,Flash)]
        if not entries:
            complete=False;continue
        cent=defaultdict(list)
        for g,o in entries:cent[(round(o.center.x,5),round(o.center.y,5))].append((g,o))
        pads=[]
        for h,pos,explicit in bores:
            matches=[(g,o) for g,o in cent[(round(pos[0],5),round(pos[1],5))]
                     if math.dist(pos,(o.center.x,o.center.y))<=.00001 and g.covers(h)]
            if len(matches)!=1:continue
            g,o=matches[0]
            identity=o.aperture.pad_function.upper()
            if identity in ("VIAPAD","SMDPAD","BGAPAD","FIDUCIALPAD","TESTPAD"):continue
            pads.append((g,pos,explicit and identity in ("","COMPONENTPAD")))
        mapped+=len(pads)
        if not pads:
            complete=False;continue
        tree=STRtree([g for g,_,_ in pads])
        exact=[p for p in pads if p[2]]
        exact_tree=STRtree([g for g,_,_ in exact])
        if wave_side==side:
            complete=complete and copper.complete and len(exact)==expected_dip
            bound_error=copper.approximation_mm+.001
        def closest(slot,center,items,index):
            # Exclude only the matching bore/pad itself, not neighbors
            # whose copper actually crosses the slot.
            if not items:return None
            i=int(index.nearest(slot))
            if items[i][1]!=center:
                return slot.distance(items[i][0]),items[i][1]
            if len(items)==1:return None
            # A global arbitrary seed can turn the search into an O(n*m)
            # whole-board scan. Expand a local envelope until it contains a
            # different pad, then use its exact distance as the search bound.
            x,y,u,v=slot.bounds
            radius=max(u-x,v-y,.001)
            bound=None
            for _ in range(32):
                indices=index.query(box(x-radius,y-radius,u+radius,v+radius))
                if len(indices)>20000:raise ValueError("槽孔邻域超限")
                others=[slot.distance(items[int(j)][0]) for j in indices if items[int(j)][1]!=center]
                if others:
                    bound=min(others);break
                radius*=2
            if bound is None:return None
            indices=index.query(box(x-bound-1e-8,y-bound-1e-8,u+bound+1e-8,v+bound+1e-8))
            if len(indices)>20000:raise ValueError("槽孔邻域超限")
            return min(((slot.distance(items[int(j)][0]),items[int(j)][1]) for j in indices if items[int(j)][1]!=center),default=None)
        for g,pos,own_dip in slots:
            hit=closest(g,pos,pads,tree)
            if hit is not None:
                measurements.append((hit[0],pos,hit[1],side))
            if wave_side==side and pos in shielded and not own_dip:
                hit=closest(g,pos,exact,exact_tree)
                if hit is not None:
                    exact_measurements.append((hit[0],pos,hit[1],side))
                    if hit[0]+copper.approximation_mm+.001<limit:
                        bad.append((hit[0],pos,hit[1],side))
    if (complete and not bad and bound_error is not None and len(exact_measurements)==len(shielded)
            and exact_measurements and min(x[0] for x in exact_measurements)-bound_error>=limit):
        d,pos,pad,side=min(exact_measurements)
        return Result("规则判定符合",f"实际波峰焊面，遮蔽槽 {len(shielded)} 个、DIP焊盘 {expected_dip} 个；完整角色和铜层映射，名义最小净距扣除几何误差仍满足限值。非实物治具验收。",pos,f"{d:.3f} mm ({side})",f"≥{limit:g} mm")
    if not measurements:return None
    d,pos,pad,side=min(bad or measurements)
    return Result(CANDIDATE if bad else "已实测·待补证据",
        f"独立槽孔 {len(slots)}；同心PTH焊盘候选 {mapped} 个层面；实际可量测槽/其他焊盘对 {len(measurements)}；已确认遮蔽槽与DIP焊盘低于限值 {len(bad)}；未解析钻孔图元 {unknown}。最近焊盘中心 ({pad[0]:.4f}, {pad[1]:.4f})。尚需实际遮蔽范围、焊接面、完整DIP和槽孔用途；候选不等同于真实工艺不符合。",
        pos,f"{d:.3f} mm ({side})",f"≥{limit:g} mm")
