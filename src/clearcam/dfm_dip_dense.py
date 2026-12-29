"""Dense DIP: separate classification, pitch, axis, wave angle and thief evidence."""
from collections import defaultdict,Counter
from itertools import combinations
import math
from shapely import Point
from shapely.errors import GEOSException
from .dfm_direct_geometry import DirectCheck,PASS,FAIL,UNKNOWN,NA
from .dfm_company import Facts
from .dfm_focus import Snapshot,xy
from .dfm_legend_pad import _trust
from .model import Flash

MEASURED="算法已测量"
TITLES=("4.6.3/4 · 密脚DIP识别","4.6.3/4 · 最小物理引脚节距",
        "4.6.3 · 引脚排列轴","4.6.3 · 排列轴与波峰过炉方向夹角",
        "4.6.4 · 末端盗锡焊盘／替代防连锡措施")
def r(i,status,m,detail):return DirectCheck(TITLES[i],status,m,detail)
def unknown(reason):return [r(i,UNKNOWN,"—",reason) for i in range(5)]
def number(x):return type(x) in (int,float) and math.isfinite(x)
def axis_angle(a,b):return math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))%180
def angle_gap(a,b):return abs((a-b+90)%180-90)
def groups_from_approved(board,e):
    # The existing physical-lead verifier performs actual PTH/diameter,
    # coverage and no shared hole checks. Must be same declared revision.
    from .dfm_cad_checks import shared_hole_connections
    rev=(board.reported_job or {}).get("revision")
    if not rev or e.get("board_revision")!=rev:return None
    if e.get("cad_workbook_revision",rev)!=rev:return None
    result=shared_hole_connections(board,e,wire_only=False)
    if not result or result.status not in ("规则判定符合","条件不适用"):return None
    comps={str(x["ref"]).strip().upper():x for x in e.get("components",[])}
    g=defaultdict(list)
    for x in e.get("cad_hole_connections",[]):
        if x.get("kind")=="lead":
            g[str(x["ref"]).strip().upper()].append(xy(x["xy"]))
    if any(comps[k].get("side") not in ("top","bottom") for k in g):return None
    return [(k,comps[k]["side"],p) for k,p in g.items()],"同版已核验实装引线清单"
def groups_from_native(board,inv,facts,e):
    from .dfm_design_via import prove_design_holes
    from .dfm_cad_pad_envelope import bound_design
    from .dfm_kicad_cad import _fields,_footprint,_nominal_mount,_global
    if not inv:return None
    # All same-version CAD and native drill identities are reconciled first.
    # A design footprint may not be actually fitted; label this scope clearly.
    prove_design_holes(board,inv,facts or Facts(),e)
    root,origin=bound_design(board,inv)
    comps=[_footprint(n) for n in _fields(root,"footprint")]
    if len({c["ref"] for c in comps})!=len(comps):return None
    result=[]
    for c in comps:
        if _nominal_mount(c)!="DIP" or "dnp" in c["attributes"]:continue
        ps=[p for p in c["pads"] if p["kind"]=="thru_hole"]
        if not ps or any(not p["pin"] for p in ps):continue
        result.append((c["ref"],c["side"],[_global(c,p,origin) for p in ps]))
    return result,"同版原生CAD名义DIP（未推断实装）"
def analyze_groups(groups,cutoff):
    dense=[];skipped=0
    for ref,side,points in groups:
        if len(points)<2:continue
        if len(points)>512 or len(set(points))!=len(points) or not all(len(p)==2 and all(map(number,p)) for p in points):
            skipped+=1;continue
        pairs=[(math.dist(a,b),axis_angle(a,b)) for a,b in combinations(points,2)]
        length=min(d for d,_ in pairs)
        # CAD coordinate tolerance is small; do not force borderline density.
        if length>cutoff+1e-9:continue
        directions=[ang for d,ang in pairs if d<=cutoff+1e-9]
        first=directions[0]
        # All nearby pair axes must agree; grid/crossed/complex footprints
        # have no unique row direction and remain for engineering.
        axis=first if all(angle_gap(first,a)<=.01 for a in directions) else None
        dense.append(dict(ref=ref,side=side,points=points,pitch=length,axis=axis))
    return dense,skipped
def dense_review(board,profile=None,evidence=None,inv=None,facts=None):
    ev=evidence or {};t=(profile or {}).get("thresholds",{})
    cutoff=t.get("bridge_pitch")
    if not number(cutoff) or cutoff<=0:return unknown("未配置批准密脚节距阈值")
    if getattr(board,"preview_only_reason",None) or ev.get("stale") or ev.get("conflict"):return unknown("仅预览或证据版本冲突")
    try:
        info=groups_from_approved(board,ev)
        if info is None and inv:
            info=groups_from_native(board,inv,facts,ev)
        if info is None:return unknown("缺同版已确认器件—物理引脚—PTH孔关联；相邻孔不能推断是同一器件。")
        groups,source=info
        if not groups:return unknown("未有可可靠核对的DIP器件组；不从空名单推断不适用。")
        dense,skipped=analyze_groups(groups,cutoff)
        if not dense:
            return [r(0,MEASURED if not skipped else UNKNOWN,f"{len(groups)}组DIP；密脚0组",f"{source}，节距阈值≤{cutoff:g} mm；不等于实际无波峰工艺。")]+[r(i,NA if not skipped else UNKNOWN,"—","未在已核对范围内识别密脚DIP；不推断未提供的工艺。") for i in range(1,5)]
        text="；".join(f"{g['ref']} {g['pitch']:.4f}mm" for g in dense[:12])
        rows=[r(0,MEASURED if not skipped else UNKNOWN,f"{len(dense)}/{len(groups)}组密脚DIP",f"{source}；阈值≤{cutoff:g} mm。"),
              r(1,MEASURED,f"最小 {min(g['pitch'] for g in dense):.6f} mm",text)]
        axes=[g for g in dense if g["axis"] is not None]
        rows.append(r(2,MEASURED if len(axes)==len(dense) else UNKNOWN,f"{len(axes)}/{len(dense)} 组轴向明确",
                      "；".join(f"{g['ref']} {g['axis']:.2f}°" for g in axes[:12])+"；板顶视图与+X轴夹角；交叉排列不猜测。"))
        proc=ev.get("process",{});direction=proc.get("wave_direction_deg")
        wave_side={"顶层":"top","底层":"bottom"}.get(getattr(facts,"wave_side",""))
        if getattr(facts,"wave_side","")=="无":
            return rows+[r(3,NA,"明确无波峰焊","只对已确认本板实际工艺。"),r(4,NA,"明确无波峰焊","只对已确认本板实际工艺。")]
        rev=(board.reported_job or {}).get("revision")
        bound=bool(rev and ev.get("board_revision")==rev and ev.get("cad_workbook_revision",rev)==rev)
        # Explicit direction represents conveyor board travel in top-view XY,
        # not a screen arrow or a flipped bottom-view direction.
        if not (bound and number(direction) and proc.get("wave_direction_confirmed") is True
                and proc.get("wave_direction_frame")=="board_top_xy" and wave_side in ("top","bottom")):
            return rows+[r(3,UNKNOWN,"未确认过炉方向","需同版实际波峰焊面及顶视XY过炉方向；未猜测默认方向。"),
                         r(4,UNKNOWN,"—","需实际过炉方向、盗锡/阻隔丝印或治具方案。")]
        targets=[g for g in dense if g["side"]!=wave_side]
        values=[(g,angle_gap(g["axis"],direction)) for g in targets if g["axis"] is not None]
        angle_text="；".join(f"{g['ref']} {v:.2f}°" for g,v in values[:12]) or "无明确夹角"
        allowed=proc.get("wave_allowed_axis_angles_deg");tol=proc.get("wave_axis_tolerance_deg");src=proc.get("wave_axis_limit_source")
        configured=(isinstance(allowed,list) and bool(allowed) and all(number(a) and 0<=a<=90 for a in allowed)
                    and number(tol) and 0<tol<=90 and isinstance(src,str) and bool(src.strip())
                    and proc.get("wave_axis_limit_confirmed") is True)
        if configured and values:
            deviations=[min(abs(v-a) for a in allowed) for _,v in values]
            state=FAIL if any(d>tol+.01 for d in deviations) else PASS if len(values)==len(targets)==len(dense) and all(d+.01<=tol for d in deviations) else UNKNOWN
        else:state=MEASURED if values and len(values)==len(dense) else UNKNOWN
        rows.append(r(3,state,angle_text,"过炉面反侧DIP引脚轴对实际导入方向的锐角；只有明确批准角度限值才判符合/异常。"))
        # A thief is a declared non-pin copper object, not any extra copper on
        # the board. The end which exits the wave last has smaller projection
        # along board travel. Report signed distance; device/process exception
        # and per-row coverage are intentionally not inferred.
        thieves=proc.get("solder_thieves",[])
        verified=[];byref={g["ref"]:g for g in targets}
        snap=Snapshot(board);cu=snap.face(wave_side,"线路")
        if isinstance(thieves,list) and _trust(cu,wave_side,"copper","positive"):
            theta=math.radians(direction);vec=(math.cos(theta),math.sin(theta))
            def proj(p):return p[0]*vec[0]+p[1]*vec[1]
            pins=[p for _,_,points in groups for p in points]
            seen=set()
            for d in thieves:
                ref=d.get("ref");p=xy(d["xy"])
                if ref not in byref or d.get("side")!=wave_side or p in seen or any(math.dist(p,q)<=.001 for q in pins):continue
                matches=[o for h,o in cu.shapes if isinstance(o,Flash) and (o.center.x,o.center.y)==p and h.covers(Point(*p))]
                if len(matches)!=1:continue
                seen.add(p);verified.append((ref,min(proj(q) for q in byref[ref]["points"])-proj(p)))
        details="；".join(f"{ref} 尾端投影余量 {d:.3f}mm" for ref,d in verified[:12])
        rows.append(r(4,MEASURED if verified else UNKNOWN,details or "无已确认盗锡焊盘",
                      "正值位于最后出波峰端；仅几何定位。盗锡/阻隔丝印/治具措施及每排有效性仍需批准的工艺证据。"))
        return rows
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,GEOSException):
        return unknown("器件/钻孔版本、几何或工艺证据不足，不强制判定。")
