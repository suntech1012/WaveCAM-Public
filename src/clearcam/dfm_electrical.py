"""Explicit CAD terminal/body pairs and locally approved limit, nominal 2D only."""
from collections import Counter
import math
from shapely import Point,STRtree
from .dfm_focus import xy,_poly
from .model import Flash
from .dfm_company import Result,CANDIDATE

def _name(v):return str(v or "").strip()

def electrical_clearance(snap,e):
    records=e.get("electrical_terminals",[])
    bodies=e.get("components",[])
    pairs=e.get("electrical_pairs",[])
    coverage=e.get("coverage",{})
    if not records or not pairs:return None
    if len(records)>20000 or len(pairs)>20000:raise ValueError("电气资料超限")
    ids=Counter(_name(x.get("id")) for x in records)
    by_ref=Counter(_name(x.get("ref")).upper() for x in bodies)
    comps={_name(x.get("ref")).upper():x for x in bodies}
    geom={};mapped={};unknown=0
    indices={}
    for side in ("top","bottom"):
        layer=snap.face(side,"线路")
        flashes=[(g,o) for g,o in layer.shapes if isinstance(o,Flash)]
        indices[side]=layer,flashes,STRtree([g for g,o in flashes])
    locs=Counter((x.get("side"),xy(x["xy"])) for x in records)
    for row in records:
        key=_name(row.get("id"));side=row.get("side")
        ref=_name(row.get("ref")).upper();pin=_name(row.get("pin"));net=_name(row.get("net"))
        p=xy(row["xy"])
        if not key or ids[key]!=1 or locs[(side,p)]!=1 or side not in indices or not ref or not pin or not net or by_ref[ref]!=1:
            unknown+=1;continue
        c=comps[ref]
        if c.get("mount") not in ("SMT","DIP") or (c.get("mount")=="SMT" and c.get("side")!=side):
            unknown+=1;continue
        layer,flashes,tree=indices[side]
        matches=[(g,o) for i in tree.query(Point(*p),predicate="covered_by") for g,o in (flashes[int(i)],)
                 if math.dist((o.center.x,o.center.y),p)<=.00001]
        if len(matches)!=1:unknown+=1;continue
        g,o=matches[0]
        role=o.aperture.pad_function.upper()
        if role not in ("","SMDPAD","BGAPAD","COMPONENTPAD") or (o.component_ref and o.component_ref.upper()!=ref) or (o.pin_number and o.pin_number!=pin) or (o.net_names and (len(o.net_names)!=1 or net!=o.net_names[0])):
            unknown+=1;continue
        # Actual terminal-metal footprint needs explicit same-version CAD
        # evidence; solder land geometry alone does not establish the lead.
        if row.get("terminal_envelope_confirmed") is not True:
            unknown+=1;continue
        try:
            physical=_poly(row)
        except (ValueError,TypeError,KeyError):
            unknown+=1;continue
        if not physical.intersects(g):
            unknown+=1;continue
        # Conservative envelope covers both the solder land and the actual
        # terminal footprint. This does not calculate physical creepage.
        geom[key]=physical.union(g)
        mapped[key]=(row,layer.complete,layer.approximation_mm)
    measured=[];bad=[];complete_pairs=True;seen=set()
    for pair in pairs:
        a=_name(pair.get("terminal"));kind=pair.get("target_kind")
        b=_name(pair.get("target"));limit=pair.get("min_mm")
        identity=(tuple(sorted((a,b))) if kind=="terminal" else (a,b),kind)
        if (not a or not b or identity in seen or kind not in ("terminal","body") or
                isinstance(limit,bool) or not isinstance(limit,(int,float)) or not math.isfinite(limit) or not 0<limit<=1000 or
                not _name(pair.get("limit_source")) or pair.get("limit_confirmed") is not True):
            complete_pairs=False;continue
        seen.add(identity)
        if a not in mapped:complete_pairs=False;continue
        item,cu_ok,error=mapped[a];side=item["side"]
        if kind=="terminal":
            if b==a or b not in mapped or mapped[b][0]["side"]!=side:complete_pairs=False;continue
            other,ok,err=mapped[b];target=geom[b];error+=err
            # Same net cannot justify a clearance violation or assumed exemption;
            # require the actual pair relation, not a guessed net voltage.
            if item["net"]==other["net"]:complete_pairs=False;continue
            cu_ok=cu_ok and ok
        else:
            ref=b.upper();other=comps.get(ref)
            if (by_ref[ref]!=1 or other is None or other.get("side")!=side or other.get("conductive_body_confirmed") is not True
                    or other.get("body_envelope_confirmed") is not True or _name(other.get("ref")).upper()==_name(item.get("ref")).upper()):
                complete_pairs=False;continue
            try:target=_poly(other)
            except (ValueError,TypeError,KeyError):complete_pairs=False;continue
        d=geom[a].distance(target);m=(d-limit,d,limit,xy(item["xy"]),a,b,kind,cu_ok,error)
        measured.append(m)
        if d+error+.001<limit:bad.append(m)
        if not cu_ok or d-error-.001<limit:complete_pairs=False
    if not measured:return None
    m=min(bad or measured,key=lambda x:x[0])
    # Closure of the design planar subcondition requires explicitly certified
    # entire pair scope; physical 3D clearance and creepage are outside it.
    complete=(coverage.get("electrical_terminals") is True and coverage.get("electrical_pairs") is True
              and coverage.get("components") is True and not unknown and complete_pairs and len(measured)==len(pairs))
    status=CANDIDATE if bad else "已实测·待补证据"
    if complete:note="已确认全部输入的二维电气对子条件；实际3D空气间隙/爬电路径及相关绝缘设计仍待核，不作为整条安全验收。"
    else:note="网络/器件及对子条件完整性、阈值来源与实际3D间隙仍待核。"
    return Result(status,f"电气端点映射 {len(mapped)}/{len(records)}；有效对子 {len(measured)}/{len(pairs)}；低于名义限值候选 {len(bad)}。最小余量对子 {m[4]} / {m[5]} ({m[6]})。"+note,m[3],f"{m[1]:.3f} mm",f"≥{m[2]:g} mm")
