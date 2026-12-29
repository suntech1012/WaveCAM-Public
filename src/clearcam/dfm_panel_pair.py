"""Same-version unit/panel nominal geometry audit.

Using exact report-declared CAD Pad Master geometry plus strict surviving
source copper, deduplicate only identical geometric exposures. This does not
establish electrical pin identity, routed manufacturing boundary or plant capability.
"""
from collections import defaultdict,Counter
from math import hypot,dist,atan2,pi,cos,sin,isfinite
from pathlib import Path
from copy import copy
import re
from shapely import Point,STRtree,box
from shapely.affinity import rotate,translate
from shapely.errors import GEOSException
from .dfm_focus import Snapshot
from .copper import _shape
from .model import Flash
from .dfm_company import Result,CANDIDATE

_TOL=.002
_MAX=5000

def _same_shape(g,h):
    return abs(g.area-h.area)<=max(1e-5,g.area*.001) and g.symmetric_difference(h).area<=max(1e-5,g.area*.001)

def _masters(board,side,snap):
    layer=board.reported_pad_masters.get(side);cu=snap.face(side,"线路")
    if layer is None or not cu.complete or not 1<=len(layer.flashes)<=_MAX:return None
    source=defaultdict(list);actual=defaultdict(list)
    for f in layer.flashes:
        x,y=f.center.x,f.center.y;g=_shape(f).surface()
        source[(round(x,5),round(y,5))].append((x,y,g))
    for g,f in cu.shapes:
        if isinstance(f,Flash):actual[(round(f.center.x,5),round(f.center.y,5))].append((f.center.x,f.center.y,g))
    points=[];duplicates=0;source_duplicates=0
    for k,group in source.items():
        x,y,g=group[0]
        # Duplicate nominal exposures are safe to collapse for geometry only
        # when they are exactly equal at the same source location.
        if any((a,b)!=(x,y) or not h.equals(g) for a,b,h in group[1:]):return None
        source_duplicates+=len(group)-1
        candidates=actual.get(k,[])
        if not candidates:return None
        if any(hypot(a-x,b-y)>1e-5 or not _same_shape(g,h) for a,b,h in candidates):return None
        if not all((a,b)==candidates[0][:2] and h.equals(candidates[0][2]) for a,b,h in candidates):return None
        duplicates+=len(candidates)-1
        points.append((x,y,translate(g,-x,-y)))
    return dict(points=points,duplicate_master=source_duplicates,duplicate_copper=duplicates)

def _rot(x,y,a):
    if a==0:return x,y
    if a==90:return -y,x
    if a==180:return -x,-y
    return y,-x

def _source_pair(single,panel):
    def stem(b,side):
        layer=b.reported_pad_masters.get(side)
        return Path(layer.source).stem.casefold() if layer and layer.source else ""
    s=[stem(single,i) for i in ("top","bottom")];p=[stem(panel,i) for i in ("top","bottom")]
    return bool(s[0] and s[0]==s[1] and p[0]==p[1] and re.fullmatch(re.escape(s[0])+r"_p[0-9]+",p[0]))

def _profile_centerline_extent(layer):
    """Bounds of declared Profile draw sweep, not conservative full-circle
    renderer bounds. Internal positive regions are not assumed to be material.
    This is an envelope only, not proof the outer contour is closed.
    """
    points=[]
    for d in layer.draws:
        a=(d.start.x,d.start.y);b=(d.end.x,d.end.y)
        points.extend((a,b))
        if not d.arc:continue
        if d.center is None:return None
        cx,cy=d.center.x,d.center.y;r=hypot(a[0]-cx,a[1]-cy)
        r2=hypot(b[0]-cx,b[1]-cy)
        if not isfinite(r) or r<=0 or abs(r-r2)>.002:return None
        a0=atan2(a[1]-cy,a[0]-cx);a1=atan2(b[1]-cy,b[0]-cx)
        sweep=((a0-a1) if d.clockwise else (a1-a0))%(2*pi)
        if sweep<1e-10:sweep=2*pi
        for angle in (0,pi/2,pi,3*pi/2):
            delta=((a0-angle) if d.clockwise else (angle-a0))%(2*pi)
            if delta<=sweep+1e-10:points.append((cx+r*cos(angle),cy+r*sin(angle)))
    if not points or any(not all(map(isfinite,q)) for q in points):return None
    return [max(x for x,y in points)-min(x for x,y in points),max(y for x,y in points)-min(y for x,y in points)]


def audit_panel_pair(single,panel,*,confirmed=False):
    if single.preview_only_reason or panel.preview_only_reason:
        return dict(enabled=False,issues=["预览工程不可建立生产拼板证据"])
    try:
        a,b=Snapshot(single),Snapshot(panel)
        src={s:_masters(single,s,a) for s in ("top","bottom")}
        dst={s:_masters(panel,s,b) for s in ("top","bottom")}
        if any(v is None for v in [*src.values(),*dst.values()]):
            return dict(enabled=False,issues=["单板/拼板同面Pad Master或严格真实铜面未能完整匹配"])
        trees={s:STRtree([Point(x,y) for x,y,_ in dst[s]["points"]]) for s in dst}
        transforms=[];visits=0
        for angle in (0,90,180,270):
            rotated={s:[(*_rot(x,y,angle),rotate(g,angle,origin=(0,0))) for x,y,g in src[s]["points"]] for s in src}
            top=dst["top"]["points"]
            anchor=min(rotated["top"],key=lambda q:sum(abs(g.area-q[2].area)<=max(1e-5,q[2].area*.001) for _,_,g in top))
            ax,ay,ag=anchor
            seeds=[(x-ax,y-ay) for x,y,g in top if _same_shape(ag,g)]
            if len(seeds)>400:return dict(enabled=False,issues=["候选阵列位置超过验证预算"])
            for dx,dy in seeds:
                used={s:set() for s in rotated};ok=True
                for side,group in rotated.items():
                    for x,y,g in group:
                        visits+=1
                        if visits>1000000:return dict(enabled=False,issues=["阵列配对超过验证预算"])
                        x+=dx;y+=dy;hits=[]
                        for j in trees[side].query(box(x-_TOL,y-_TOL,x+_TOL,y+_TOL)):
                            j=int(j);xx,yy,h=dst[side]["points"][j]
                            if hypot(x-xx,y-yy)<=_TOL and _same_shape(g,h):hits.append(j)
                        if len(hits)!=1 or hits[0] in used[side]:ok=False;break
                        used[side].add(hits[0])
                    if not ok:break
                if ok:transforms.append((angle,dx,dy,used))
        if not transforms:return dict(enabled=False,issues=["未发现完整的双面阵列几何匹配"])
        coverage={};ambiguous=0
        for side in ("top","bottom"):
            hits=Counter(i for _,_,_,u in transforms for i in u[side])
            ambiguous+=sum(n>1 for n in hits.values())
            coverage[side]=dict(unit_pads=len(src[side]["points"]),panel_pads=len(dst[side]["points"]),
                                matched=len(hits),extra=len(dst[side]["points"])-len(hits),
                                duplicate_master=dst[side]["duplicate_master"],duplicate_copper=dst[side]["duplicate_copper"])
        if ambiguous:return dict(enabled=False,issues=["阵列变换共享同一源位置，无法唯一确认"],coverage=coverage)
        positions=[dict(angle=t[0],x=t[1],y=t[2]) for t in transforms]
        # Count grid dimensions only if the full grid is demonstrated; no guess.
        def cluster(vals):
            out=[]
            for v in sorted(vals):
                if not out or v-out[-1]>_TOL:out.append(v)
            return out
        xs=cluster([x for _,x,_,_ in transforms]);ys=cluster([y for _,_,y,_ in transforms])
        grid=None
        if len({t[0] for t in transforms})==1 and len(xs)*len(ys)==len(transforms):
            if all(sum(abs(x-x0)<=_TOL and abs(y-y0)<=_TOL for _,x,y,_ in transforms)==1 for x0 in xs for y0 in ys):
                grid=dict(columns=len(xs),rows=len(ys),pitch_x=[b-a for a,b in zip(xs,xs[1:])],pitch_y=[b-a for a,b in zip(ys,ys[1:])])
        min_gap=None;overlap=0.;nominal_unit=False
        if a.profile is not None and len(transforms)<=200:
            geoms=[translate(rotate(a.profile,angle,origin=(0,0)),x,y) for angle,x,y,_ in transforms]
            ds=[g.distance(h) for i,g in enumerate(geoms) for h in geoms[:i]]
            min_gap=min(ds) if ds else None
            overlap=max([g.intersection(h).area for i,g in enumerate(geoms) for h in geoms[:i]],default=0.)
            nominal_unit=bool(a.outline and a.outline[2][0])
        frame=None;frame_kind="未确认"
        if b.profile is not None and b.outline and not b.outline[2][0]:
            x,y,u,v=b.profile.bounds;frame=[u-x,v-y];frame_kind="闭合名义中心线"
        elif panel.reported_sim_profile:
            frame=_profile_centerline_extent(panel.reported_sim_profile)
            if frame is not None:frame_kind="报告声明Profile外部中心线外包络（非确认生产边界）"
        return dict(enabled=bool(confirmed),name_pair=_source_pair(single,panel),coverage=coverage,transforms=positions,
                    grid=grid,unit_profile_repaired=nominal_unit,min_unit_gap_mm=min_gap,max_nominal_overlap_mm2=overlap,
                    panel_frame_mm=frame,panel_frame_kind=frame_kind,
                    issues=[] if confirmed else ["未确认同版生产拼板，只作诊断"])
    except (ValueError,ArithmeticError,TypeError,GEOSException) as exc:
        return dict(enabled=False,issues=["阵列几何不能严格核对："+str(exc)[:100]])

def panel_rule(a,rule):
    if not a or a.get("enabled") is not True or not a.get("transforms"):return None
    n=len(a["transforms"]);g=a.get("grid");gtext=f"{g['columns']}列×{g['rows']}行" if g else "非规则阵列"
    covers=a["coverage"];s=f"顶面 {covers['top']['matched']}/{covers['top']['panel_pads']}、底面 {covers['bottom']['matched']}/{covers['bottom']['panel_pads']}"
    note=(f"已确认同版本源Pad Master与实际铜面几何一致；共 {n} 个完整双面单元 ({gtext})，{s} 个名义焊盘位置；"
          f"同一几何重复曝光去重仅用于阵列定位；额外顶/底 {covers['top']['extra']}/{covers['bottom']['extra']} 个，"
          "未认定其用途或电气身份。")
    if rule=="4.1.4b":
        frame=a.get("panel_frame_mm");gap=a.get("min_unit_gap_mm")
        measure=f"{n} 单元"+(f"；框 {frame[0]:.3f}×{frame[1]:.3f} mm" if frame else "")+(f"；名义最小单元间隙 {gap:.3f} mm" if gap is not None else "")
        note+=f"外形口径：{a['panel_frame_kind']}。"
        if g:
            px=", ".join(f"{v:.3f}" for v in g["pitch_x"])
            py=", ".join(f"{v:.3f}" for v in g["pitch_y"])
            note+=f"名义列距 {px or '—'} mm，行距 {py or '—'} mm。"
        if gap is not None and gap<.002:note+="最小间隙接近零，不能据此推断V割或确定实际制造净距。"
        note+=""+("单板轮廓为有界微缝名义恢复，不确认实际V割/锣板边界。" if a.get("unit_profile_repaired") else "")
        note+="仍需批准的生产轮廓、分板方式和适用厂区规则；不把推荐值作硬性判废。"
        return Result("已实测·待补证据",note,None,measure,"生产拼板外形、单元间隙及适用厂区")
    if rule=="4.3.4c":
        angle=Counter(t["angle"] for t in a["transforms"])
        note+="已测阵列方向；未确认局部/全局Mark类型、阻焊开窗及防反设计。"
        return Result("已实测·待补证据",note,None,"；".join(f"{k}°：{v} 单元" for k,v in sorted(angle.items())),"拼板基准一致及Mark")
    return None
