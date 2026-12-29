"""Compare explicit CAD declarations with actual imported manufacturing geometry."""
from collections import Counter,defaultdict
import math,re
from shapely import Point,STRtree
from .dfm_focus import xy
from .dfm_drill_report import plating
from .dfm_nominal import serious_warnings
from .dfm_company import Result,CANDIDATE
from .dfm import circles
from .model import Flash

def _key(p):return tuple(round(x,5) for x in p)
def _name(s):return str(s or "").strip()

def locating_holes(board,e):
    records=e.get("cad_locating_holes",[])
    coverage=e.get("coverage",{}).get("cad_locating_holes") is True
    if not records:
        return Result("条件不适用","已确认同版完整CAD定位孔清单，不含封装NPTH定位孔。") if coverage and "cad_locating_holes" in e else None
    drills=defaultdict(list);unknown_layers=0
    for l in board.layers:
        if l.kind!="钻孔":continue
        if not circles(l):
            unknown_layers+=1;continue
        for f in l.flashes:
            p=(f.center.x,f.center.y)
            drills[_key(p)].append((p,f.aperture.size_x,plating(l,f)))
    seen=Counter(_key(xy(r["xy"])) for r in records)
    tested=[];bad=[];unmatched=0
    for row in records:
        p=xy(row["xy"]);key=_key(p);d=row.get("diameter_mm");layer=row.get("cad_layer")
        if (seen[key]!=1 or not _name(row.get("ref")) or type(d) not in (int,float) or not math.isfinite(d) or d<=0
                or layer not in ("drill","keepout","mechanical") or row.get("npth") is not True):
            unmatched+=1;continue
        at=[(q,z,v) for q,z,v in drills[key] if math.dist(p,q)<=.00001 and abs(d-z)<=.005001]
        if layer!="drill":
            bad.append((p,"封装定位孔CAD层属性不是钻孔层"))
        if len(at)!=1:
            unmatched+=1;continue
        tested.append(p)
        if at[0][2] is not False:
            if at[0][2] is True:bad.append((p,"CAD声明NPTH但制造钻孔报告为PTH"))
            else:unmatched+=1
    if not tested and not bad:return None
    status=CANDIDATE if bad else "规则判定符合" if coverage and not unmatched and not unknown_layers and len(tested)==len(records) else "已实测·待补证据"
    point=bad[0][0] if bad else tested[0]
    note=f"定位孔CAD声明 {len(records)} 个；精确匹配钻孔 {len(tested)} 个；异常候选 {len(bad)}；无法确认 {unmatched}；未知钻孔层 {unknown_layers}。"
    if bad:note+=bad[0][1]
    return Result(status,note,point,f"{len(tested)}/{len(records)} 个","CAD定位孔在钻孔层且与明确NPTH一致")

def _pad_indices(snap):
    result={}
    for side in ("top","bottom"):
        layer=snap.face(side,"线路")
        flashes=[(g,o) for g,o in layer.shapes if isinstance(o,Flash)]
        result[side]=layer,flashes,STRtree([g for g,o in flashes])
    return result

def _pad_match(indices,side,pos):
    if side not in indices:return None
    layer,fs,tree=indices[side]
    matches=[(g,o) for i in tree.query(Point(*pos),predicate="covered_by") for g,o in (fs[int(i)],)
             if math.dist((o.center.x,o.center.y),pos)<=.00001]
    return (layer,*matches[0]) if len(matches)==1 else None

def smd_attributes(snap,e):
    items=e.get("cad_smd_pads",[])
    coverage=e.get("coverage",{}).get("cad_smd_pads") is True
    if not items:return None
    indices=_pad_indices(snap)
    counts=Counter((r.get("side"),_key(xy(r["xy"]))) for r in items)
    refs=Counter((_name(r.get("ref")).upper(),_name(r.get("pin")),r.get("side")) for r in items)
    components={_name(r.get("ref")).upper():r for r in e.get("components",[])}
    component_counts=Counter(_name(r.get("ref")).upper() for r in e.get("components",[]))
    verified=[];bad=[];missing=0;incomplete=False;seen_pins=Counter()
    for r in items:
        p=xy(r["xy"]);side=r.get("side");ref=_name(r.get("ref")).upper();pin=_name(r.get("pin"))
        if (counts[(side,_key(p))]!=1 or refs[(ref,pin,side)]!=1 or not ref or not pin or
                any(type(r.get(k)) is not bool for k in ("th","via","smd"))):
            missing+=1;continue
        c=components.get(ref)
        if c is None or component_counts[ref]!=1 or c.get("mount")!="SMT" or c.get("side")!=side:
            missing+=1;continue
        m=_pad_match(indices,side,p)
        if m is None:missing+=1;continue
        layer,g,o=m
        if (o.component_ref and o.component_ref.upper()!=ref or o.pin_number and o.pin_number!=pin):
            missing+=1;continue
        verified.append(p);seen_pins[ref]+=1;incomplete=incomplete or not layer.complete
        role=o.aperture.pad_function.upper()
        if not r["smd"] or r["th"] or r["via"] or role in ("VIAPAD","COMPONENTPAD"):
            bad.append(p)
        elif role not in ("","SMDPAD","BGAPAD"):
            missing+=1
    complete_inventory=e.get("coverage",{}).get("components") is True and all(k and v==1 for k,v in component_counts.items())
    if complete_inventory:
        for ref,c in components.items():
            if c.get("mount")!="SMT":continue
            n=c.get("pin_count",2 if c.get("small_two_terminal") is True else None)
            if type(n) is not int or n<=0 or seen_pins[ref]!=n:complete_inventory=False
    if not verified:return None
    status=CANDIDATE if bad else "规则判定符合" if coverage and complete_inventory and not missing and not incomplete else "已实测·待补证据"
    return Result(status,f"独立CAD SMD引脚属性与本版铜闪光逐一匹配 {len(verified)}/{len(items)}；TH/via/非SMD冲突候选 {len(bad)}；未知 {missing}。"
        +"完整器件及引脚数确认后才名义闭环；旧Gerber未带属性时不从形状猜。",bad[0] if bad else verified[0],f"{len(verified)} 个引脚","SMD Pad 不含 TH/via 属性")

def testpoint_attributes(snap,e):
    items=e.get("cad_test_points",[])
    coverage=e.get("coverage",{}).get("cad_test_points") is True
    if not items:return None
    counts=Counter((r.get("side"),_key(xy(r["xy"]))) for r in items)
    names=Counter(_name(r.get("cad_name")).upper() for r in items)
    indices=_pad_indices(snap)
    checked=[];bad=[];missing=0;complete=True
    for r in items:
        p=xy(r["xy"]);side=r.get("side");name=_name(r.get("cad_name")).upper()
        if counts[(side,_key(p))]!=1 or not name or names[name]!=1 or type(r.get("test_point")) is not bool or type(r.get("cad_footprint")) is not bool:
            missing+=1;continue
        m=_pad_match(indices,side,p)
        if m is None:missing+=1;continue
        layer,g,o=m;complete=complete and layer.complete
        checked.append(p)
        if not (r["test_point"] and r["cad_footprint"] and re.fullmatch(r"TP[0-9]+",name)):
            bad.append(p)
    if not checked:return None
    status=CANDIDATE if bad else "规则判定符合" if coverage and complete and not missing else "已实测·待补证据"
    return Result(status,f"已匹配 CAD 测试点 {len(checked)}/{len(items)}；命名/属性/封装异常候选 {len(bad)}；未确认 {missing}。非探针可达性及网络测试覆盖判定。",bad[0] if bad else checked[0],f"{len(checked)} 个点","明确Test Point属性、CAD封装及TP+数字名称")


def mark_attributes(snap,e):
    """Scope and CAD footprint naming only; not fiducial diameter or alignment."""
    records=e.get("fiducials",[])
    coverage=e.get("coverage",{}).get("fiducials") is True
    indices=_pad_indices(snap)
    # A positive X2 fiducial declaration defeats a missing/empty inventory.
    x2=set()
    for side,(layer,fs,_) in indices.items():
        for g,o in fs:
            if str(o.aperture.pad_function).replace("_","").lower()=="fiducialpad":
                x2.add((side,_key((o.center.x,o.center.y))))
    if not records:
        if coverage and "fiducials" in e and not x2 and all(layer.complete for layer,_,_ in indices.values()):
            return Result("条件不适用","已确认同版完整CAD Mark清单为空，且未见明确X2 Mark属性。")
        return None
    counts=Counter((r.get("side"),_key(xy(r["xy"]))) for r in records)
    checked=[];bad=[];missing=0;declared=set()
    for r in records:
        side=r.get("side");p=xy(r["xy"]);k=(side,_key(p))
        scope=r.get("scope");name=_name(r.get("cad_name")).casefold()
        if counts[k]!=1 or scope not in ("global","local") or not name or type(r.get("cad_footprint")) is not bool:
            missing+=1;continue
        m=_pad_match(indices,side,p)
        if not m or not m[0].complete:missing+=1;continue
        role=m[2].aperture.pad_function.upper().replace("_","")
        if role and role!="FIDUCIALPAD":
            missing+=1;continue
        declared.add(k);checked.append(p)
        allowed={"fid","mark"} if scope=="global" else {"local fid","local mark"}
        if not r["cad_footprint"] or name not in allowed:bad.append(p)
    missing+=len(x2-declared)
    if not checked:return None
    status=CANDIDATE if bad else "规则判定符合" if coverage and missing==0 else "已实测·待补证据"
    return Result(status,f"CAD Mark记录 {len(records)}，与同面真实铜闪光匹配 {len(checked)}，封装/命名异常 {len(bad)}，未确认 {missing}。仅核对CAD对象和名称，不判定尺寸和贴装定位。",bad[0] if bad else checked[0],f"{len(checked)}/{len(records)} 个","全局 FID/Mark；局部 Local FID/Local Mark")


def shared_hole_connections(board,e,*,wire_only):
    """Check actual declared lead-to-drill assignment; never infer identity from gaps.
    Distinguish each physical lead and wire end (not logical net or pad number)."""
    records=e.get("cad_hole_connections",[])
    if not records:return None
    holes=defaultdict(list);unknown_drill=False
    for l in board.layers:
        if l.kind!="钻孔":continue
        if not circles(l):unknown_drill=True;continue
        for f in l.flashes:
            p=(f.center.x,f.center.y)
            holes[_key(p)].append((p,f.aperture.size_x,plating(l,f)))
    components=e.get("components",[])
    refs=Counter(_name(c.get("ref")).upper() for c in components)
    component_map={_name(c.get("ref")).upper():c for c in components}
    expected=set();complete=e.get("coverage",{}).get("components") is True and all(k and n==1 for k,n in refs.items())
    for ref,c in component_map.items():
        if c.get("mount") not in ("SMT","DIP"):complete=False;continue
        if c["mount"]!="DIP":continue
        ids=c.get("physical_lead_ids")
        if not isinstance(ids,list) or not ids or not all(isinstance(i,str) and i.strip() for i in ids) or len(set(ids))!=len(ids):complete=False;continue
        expected.update(("lead",ref,i) for i in ids)
    wires=e.get("process",{}).get("wire_end_ids")
    if not isinstance(wires,list) or not all(isinstance(w,str) and w.strip() for w in wires) or len(set(wires))!=len(wires):complete=False;wires=[]
    expected.update(("wire","",w) for w in wires)
    seen=Counter();group=defaultdict(set);missing=0;verified=0
    for r in records:
        kind=r.get("kind");ref=_name(r.get("ref")).upper();pin=_name(r.get("lead_id"))
        if kind=="wire" and not ref and pin:identity=(kind,"",pin)
        elif kind=="lead" and ref and pin and refs[ref]==1 and component_map[ref].get("mount")=="DIP":identity=(kind,ref,pin)
        else:missing+=1;continue
        pos=xy(r["xy"]);key=_key(pos);dia=r.get("diameter_mm")
        if type(dia) not in (int,float) or not math.isfinite(dia) or dia<=0:missing+=1;continue
        matches=[(q,d,v) for q,d,v in holes[key] if math.dist(pos,q)<=.00001 and abs(d-dia)<=.005001]
        if len(matches)!=1 or matches[0][2] is not True:missing+=1;continue
        seen[identity]+=1;group[key].add(identity);verified+=1
    if not verified:return None
    bad=[]
    for key,ids in group.items():
        if wire_only:
            if {i[0] for i in ids}=={"wire","lead"}:bad.append(key)
        elif len(ids)>1:bad.append(key)
    all_ok=complete and not unknown_drill and e.get("coverage",{}).get("cad_hole_connections") is True and not missing and set(seen)==expected and all(v==1 for v in seen.values())
    status=CANDIDATE if bad else "规则判定符合" if all_ok else "已实测·待补证据"
    if all_ok and not any(k[0]=="lead" for k in expected):status="条件不适用"
    elif all_ok and wire_only and not wires:status="条件不适用"
    return Result(status,f"实际导线端/器件物理引线到唯一PTH孔映射 {verified}/{len(records)}；同孔冲突 {len(bad)}；不完整/不匹配 {missing}。只有完整物理引线及导线端清单匹配才闭环。",bad[0] if bad else next(iter(group)),f"{len(group)} 个孔；{len(bad)} 个共享候选","导线与器件引脚不共孔" if wire_only else "不同物理引线不共金属化孔")


def sot89_middle_pad(snap,e):
    """Specific SOT-89-SGM2205 CAD pin-2 one-body requirement only.
    Must tie every declared CAD pad object to its actual same-face copper flash.
    Different pad objects remain split even if joined by routing elsewhere."""
    rows=e.get("cad_sot89_pads",[])
    if not rows:return None
    indices=_pad_indices(snap)
    from .dfm_pad_master import match_master
    verified_master={}
    for side,layer in snap.board.reported_pad_masters.items():
        cu,flashes,_=indices[side]
        if cu.complete:
            m=match_master(layer,flashes)
            if m.complete:verified_master[side]={i for i,_,_ in m.matched}
    inventory=defaultdict(list)
    for source in ("components","assembly_scope"):
        for c in e.get(source,[]):inventory[_name(c.get("ref")).upper()].append(c)
    groups=defaultdict(list);seen=set();missing=0;checked=0
    for r in rows:
        ref=_name(r.get("ref")).upper();pin=_name(r.get("pin"));obj=_name(r.get("object_id"));side=r.get("side")
        p=xy(r["xy"])
        if _name(r.get("footprint")).upper()!="SOT-89-SGM2205" or pin!="2" or not obj or ref not in inventory:
            missing+=1;continue
        if not all(c.get("mount")=="SMT" and c.get("side",side)==side for c in inventory[ref]):missing+=1;continue
        key=(ref,obj,side,_key(p))
        if key in seen:missing+=1;continue
        seen.add(key)
        m=_pad_match(indices,side,p)
        if not m or not m[0].complete:missing+=1;continue
        layer,g,f=m
        if (f.component_ref and f.component_ref.upper()!=ref) or (f.pin_number and f.pin_number!=pin):missing+=1;continue
        exact=bool(f.component_ref and f.component_ref.upper()==ref and f.pin_number==pin)
        if not exact:
            _,fs,tree=indices[side]
            hits=[int(i) for i in tree.query(Point(*p),predicate="covered_by") if fs[int(i)][1] is f]
            exact=len(hits)==1 and hits[0] in verified_master.get(side,set())
        if not exact:missing+=1;continue
        groups[ref].append((obj,side,p,g));checked+=1
    if not checked:return None
    bad=[]
    for ref,items in groups.items():
        # CAD duplicate object ID with two positions cannot prove one continuous pad.
        nobj=len({x[0] for x in items});nloc=len({(x[1],_key(x[2])) for x in items})
        if nobj>1 and nloc>1:bad.append(items[0][2])
        elif len(items)!=1:missing+=1
        elif items[0][3].geom_type!="Polygon":bad.append(items[0][2])
    # Detect known additional X2 pin-2 objects missing from the declared CAD
    # list: a contradictory graphic cannot turn an incomplete list into pass.
    for ref,items in groups.items():
        actual={(side,_key((f.center.x,f.center.y))) for side,(_,fs,_) in indices.items()
                for _,f in fs if f.component_ref and f.component_ref.upper()==ref and f.pin_number=="2"}
        declared={(side,_key(pos)) for _,side,pos,_ in items}
        if actual-declared:missing+=len(actual-declared)
    # Coverage is specific to all actual target footprint middle pads.
    complete=e.get("coverage",{}).get("cad_sot89_pads") is True and (e.get("coverage",{}).get("components") is True or e.get("coverage",{}).get("assembly_scope") is True)
    status=CANDIDATE if bad else "规则判定符合" if complete and not missing else "已实测·待补证据"
    return Result(status,f"指定SOT-89-SGM2205中间2脚：{len(groups)}个器件、{checked}/{len(rows)}个独立CAD对象与实际铜形匹配；分裂候选 {len(bad)}，未确认 {missing}。不将走线连接替代为单一CAD焊盘。",bad[0] if bad else next(iter(groups.values()))[0][2],f"{checked} 个焊盘对象","每颗中间2脚CAD焊盘一体")
