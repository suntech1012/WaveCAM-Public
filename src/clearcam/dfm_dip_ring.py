"""DIP hole-to-pad layout dimensions, separate from plated-via/IPC acceptance."""
import math
from collections import defaultdict
from shapely import Point,STRtree
from .dfm_focus import xy
from .dfm_drill_report import plating
from .dfm_nominal import serious_warnings
from .dfm_company import Result,CANDIDATE
from .model import Flash

RING_KEYS={"dip_ring_break1","dip_ring_break2","dip_ring_add1","dip_ring_add2","dip_ring_add3",
           "dip_ring_close_neighbor","dip_ring_trim_min","dip_ring_pitch"}

def dip_ring_layout(snapshot,board,e,t):
    # Exact identity first. An exposed drill reported PTH does NOT establish DIP.
    declarations=defaultdict(list)
    for h in e.get("holes",[]):
        try:declarations[xy(h["xy"])].append(h)
        except (ValueError,TypeError,KeyError):continue
    holes=[];unknown=0
    for l in board.layers:
        if l.kind!="钻孔":continue
        if l.negative or serious_warnings(l) or l.draws or l.regions:
            unknown+=l.object_count;continue
        for f in l.flashes:
            if not f.aperture.is_round or f.polarity!="D" or plating(l,f) is not True:
                continue
            if l.native_drill_function.get(f.aperture.code)=="via" or str(f.aperture.pad_function).upper()=="VIADRILL":
                continue
            pos=(f.center.x,f.center.y);d=f.aperture.size_x
            declared=declarations[pos]
            role=str(f.aperture.pad_function).upper()
            explicit=role=="COMPONENTDRILL" or len(declared)==1 and declared[0].get("role")=="dip"
            if len(declared)>1 or len(declared)==1 and declared[0].get("role") not in ("dip",""):
                explicit=False
            holes.append((pos,d,explicit))
    if not holes:return None
    measurements=[];bad=[];other=0;unconfirmed=0
    for side in ("top","bottom"):
        layer=snapshot.face(side,"线路")
        entries=[(g,o) for g,o in layer.shapes if isinstance(o,Flash)]
        if not entries:continue
        tree=STRtree([g for g,o in entries])
        for pos,d,explicit in holes:
            point=Point(*pos)
            hits=tree.query(point,predicate="covered_by")
            matches=[(g,o) for i in hits for g,o in (entries[int(i)],)
                     if math.dist(pos,(o.center.x,o.center.y))<=.00001]
            if len(matches)!=1:
                other+=1;continue
            g,o=matches[0]
            # Compare exact circular pad diameter, not connected copper or a
            # trimmed/elliptical exception whose compensation needs own check.
            if not o.aperture.is_round or o.aperture.macro_geometry or o.aperture.hole:
                other+=1;continue
            dia=o.aperture.size_x
            if not g.covers(point) or abs(g.area-math.pi*(dia/2)**2)>max(.001,dia*.001):
                other+=1;continue
            added=t["dip_ring_add1"] if d<=t["dip_ring_break1"] else t["dip_ring_add2"] if d<=t["dip_ring_break2"] else t["dip_ring_add3"]
            required=d+added
            m=(dia-required,pos,d,dia,required,side)
            measurements.append(m)
            if explicit:
                if dia+1e-7<required:bad.append(m)
                if not layer.complete:unconfirmed+=1
            else:unconfirmed+=1
    if not measurements:return None
    chosen=min(bad or measurements,key=lambda x:x[0])
    return Result(CANDIDATE if bad else "已实测·待补证据",
       f"PTH圆孔 {len(holes)} 个；同心圆焊盘实测 {len(measurements)} 个层面；明确DIP且名义直径不足 {len(bad)} 处；未确认DIP身份/完整层面 {unconfirmed} 处；特殊或缺失匹配 {other} 处。孔径档位与椭圆削铜、补偿、实际孔径及布线例外另核。",
       chosen[1],f"孔Ø{chosen[2]:.3f} / 盘Ø{chosen[3]:.3f} mm ({chosen[5]})",f"当前名义圆盘Ø≥{chosen[4]:.3f} mm")
