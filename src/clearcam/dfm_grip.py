"""Physical component-envelope clearance to explicitly declared grip edges."""
from shapely import LineString,Polygon
from shapely.ops import unary_union
from .dfm_focus import _poly,xy
from .dfm_company import Result,CANDIDATE
from .dfm_nominal import ARC_ERROR

GRIP_KEYS={"grip_component_min","track_component_min"}

def grip_clearance(snapshot,board,e,limit,*,track=False):
    proc=e.get("process",{});coverage=e.get("coverage",{})
    if snapshot.profile is None or not isinstance(snapshot.profile,Polygon) or snapshot.outline is None:return None
    outer=snapshot.profile.exterior
    role=board.confirmed_dfm_profile is not None or sum(l.file_function[:1]==("profile",) for l in board.layers if l.kind=="板框")==1
    complete=bool(role and not snapshot.outline[2][0] and coverage.get("components") is True
                  and coverage.get("component_envelopes") is True)
    if track:
        if proc.get("track_without_rail") is not True:return None
        edge=outer
    else:
        # An edge list refers to the actual production board/panel outline
        # in the same top-view millimetre coordinates, not just its bounding box.
        raw=proc.get("grip_edges",[])
        if not isinstance(raw,list) or not raw or len(raw)>64:return None
        segments=[]
        for endpoints in raw:
            a,b=map(xy,endpoints)
            if a==b:return None
            line=LineString((a,b))
            if not outer.covers(line):return None
            segments.append(line)
        edge=unary_union(segments)
        complete=complete and coverage.get("grip_edges") is True
    parts=e.get("components",[])
    if not parts:return None
    seen=set();values=[];unknown=0
    for item in parts:
        ref=str(item.get("ref","")).strip().upper()
        if not ref or ref in seen or item.get("side") not in ("top","bottom") or item.get("mount") not in ("SMT","DIP"):
            unknown+=1;continue
        seen.add(ref)
        try:g=_poly(item)
        except (ValueError,TypeError,KeyError):unknown+=1;continue
        if not snapshot.profile.covers(g):
            # Outside board is independently suspicious; do not treat as large clearance.
            if g.intersects(edge):d=0.
            else:unknown+=1;continue
        else:d=g.distance(edge)
        values.append((d,xy(item["xy"]),ref))
    if not values:return None
    d,pos,ref=min(values);error=ARC_ERROR+snapshot.outline[2][1]
    status=CANDIDATE if d+error<limit else "已实测·待补证据"
    if complete and not unknown and d-error>limit:
        status="规则判定符合"
    label="无工艺边过炉外边界" if track else "明确夹持边"
    return Result(status,f"{label}；已测 {len(values)} 个器件实际矩形包络，最小净距器件 {ref}；缺失/超出板框 {unknown} 个。"
        +"名义几何，不代替实际轨道/装配验收。"+("覆盖完整。" if complete and not unknown else "待确认生产板框、全部夹持边和包含引脚的实际装配包络。"),
        pos,f"{d:.3f} mm",f"{'>' if track else '≥'}{limit:g} mm")
