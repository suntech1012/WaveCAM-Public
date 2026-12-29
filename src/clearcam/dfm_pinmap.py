"""CAD-linked pad and hole evidence. No nearest-neighbour identity guesses."""
from collections import Counter
import math
from shapely import Point, STRtree
from shapely.affinity import rotate
from shapely.errors import GEOSException
from .model import Flash
from .dfm_company import Result, CANDIDATE
from .dfm_focus import xy

def _ref(value):
    return str(value or "").strip().upper()

def _pad_index(snap, side):
    layer = snap.face(side, "线路")
    flashes = [(g, obj) for g, obj in layer.shapes if isinstance(obj, Flash)]
    return layer, flashes, STRtree([g for g, _ in flashes]) if flashes else None

def _pad_at(index, pos):
    layer, flashes, tree = index
    if tree is None:
        return None
    point = Point(*pos)
    ids = tree.query(point, predicate="covered_by")
    found = [(g, obj) for j in ids for g, obj in [flashes[int(j)]]
             if math.dist((obj.center.x, obj.center.y), pos) <= 0.00001]
    return found[0][0] if len(found) == 1 else None

def small_pad_symmetry(snapshot, evidence):
    """Table restriction: two-end chip pads must match centrally, not just area."""
    components = evidence.get("components", [])
    coverage = evidence.get("coverage", {})
    pads = evidence.get("smd_pads", [])
    if not components:
        return None
    counts = Counter(_ref(c.get("ref")) for c in components)
    complete = bool(coverage.get("components") is True and all(k and v == 1 for k,v in counts.items()))
    smt = [c for c in components if c.get("mount") == "SMT"]
    complete = complete and all(c.get("mount") in ("SMT","DIP") for c in components)
    unknown = [c for c in smt if type(c.get("small_two_terminal")) is not bool]
    complete = complete and not unknown
    relevant = [c for c in smt if c.get("small_two_terminal") is True]
    if not relevant:
        return Result("条件不适用","已确认完整装配清单，不含本条适用的两端小规格器件。") if complete else None
    complete = complete and coverage.get("smd_pads") is True
    by_ref = {}
    for pad in pads:
        by_ref.setdefault(_ref(pad.get("ref")), []).append(pad)
    indices = {side:_pad_index(snapshot,side) for side in ("top","bottom")}
    measured=[]; bad=[]; undecided=[]
    for c in relevant:
        ref=_ref(c.get("ref")); side=c.get("side")
        records=by_ref.get(ref,[])
        if (counts[ref]!=1 or side not in indices or len(records)!=2
                or any(p.get("side")!=side for p in records)
                or {_ref(p.get("pin")) for p in records}!={"1","2"}):
            undecided.append(ref);continue
        try:
            p1,p2=[xy(p["xy"]) for p in records]
            if p1==p2:raise ValueError("same pad")
            g1,g2=[_pad_at(indices[side],p) for p in (p1,p2)]
            if g1 is None or g2 is None or g1.intersects(g2):
                raise ValueError("indeterminate pad")
            # Align the opposing pad by the exact 180-degree transform.
            # Prove nominal congruence and symmetry about their shared midpoint.
            center=xy(c["xy"])
            paired=rotate(g2,180,origin=center)
            delta=g1.hausdorff_distance(paired)
            err=4*indices[side][0].approximation_mm+1e-8
            measured.append((delta,p1,ref))
            if delta>err:bad.append((delta,p1,ref))
            elif delta>1e-7 or not indices[side][0].complete:
                undecided.append(ref)
        except (ValueError,KeyError,TypeError,GEOSException):
            undecided.append(ref)
    if not measured:return Result("待补证据","需提供匹配板版本的完整两端器件封装分类及引脚—焊盘映射。")
    worst=max(measured)
    detail=f"两端小规格器件 {len(relevant)} 个；几何实测 {len(measured)} 个；不对称候选 {len(bad)} 个；映射或几何未确认 {len(undecided)} 个；分类未知 {len(unknown)} 个。依据两端铜面180°对应关系，仅判名义铜形。"
    if any(p.get("source")=="KiCad CAD+Gerber" for p in pads):
        detail+=" 映射来源：已确认同版原生CAD+源Gerber。"
    if bad:
        q=max(bad)
        return Result(CANDIDATE,detail+f" 最大差异位号 {q[2]}，建议统一两端焊盘形状及尺寸。",q[1],f"{q[0]:.6f} mm","两端名义对称")
    if complete and not undecided and len(measured)==len(relevant):
        return Result("规则判定符合",detail,worst[1],f"{worst[0]:.6f} mm","两端名义对称")
    return Result("已实测·待补证据",detail,worst[1],f"{worst[0]:.6f} mm","两端名义对称")


def x2_pad_map(snapshot,evidence):
    """Derive exact ref/pin identities from outer copper X2 object attributes.
    Completeness requires the confirmed fitted inventory and explicit pad roles;
    duplicates, missing/partial layers or unknown flash roles keep it false.
    """
    comps=evidence.get("components",[])
    refs={_ref(c.get("ref")):c for c in comps}
    valid_refs=bool(comps and len(refs)==len(comps) and "" not in refs and
                    evidence.get("coverage",{}).get("components") is True and
                    all(c.get("mount") in ("SMT","DIP") and c.get("side") in ("top","bottom") for c in comps))
    result=[];seen=set();locations=set();ok=valid_refs
    expected={r for r,c in refs.items() if c.get("mount")=="SMT"}
    known_other={"VIAPAD","COMPONENTPAD","FIDUCIALPAD","TESTPAD","WASHERPAD","HEATSINKPAD","CASTELLATEDPAD"}
    for side in ("top","bottom"):
        cu=snapshot.face(side,"线路")
        if not cu.complete:
            ok=False
        for g,obj in cu.shapes:
            if not isinstance(obj,Flash):continue
            role=str(obj.aperture.pad_function).replace("_","").upper()
            r=_ref(obj.component_ref);pin=str(obj.pin_number or "").strip()
            if role not in ("SMDPAD","BGAPAD"):
                if role not in known_other:ok=False
                continue
            if not r or not pin:
                ok=False;continue
            # Confirm on the declared mounted side. DNP/unknown refs aren't
            # silently discarded as proof of full mapped coverage.
            if r not in refs or refs[r].get("mount")!="SMT" or refs[r].get("side")!=side:
                ok=False;continue
            pos=(obj.center.x,obj.center.y);key=(r,pin.upper());loc=(side,*pos)
            if key in seen or loc in locations:
                ok=False;continue
            if not g.covers(Point(*pos)):ok=False;continue
            seen.add(key);locations.add(loc)
            result.append({"ref":r,"pin":pin,"side":side,"xy":list(pos),"source":"Gerber X2"})
    counts=Counter(p["ref"] for p in result)
    # Full per-component pad coverage needs an explicit expected count, not
    # merely at least one attributed flash per ref. A confirmed two-terminal
    # device has exactly two electrical pins; other devices need pin_count.
    for ref in expected:
        c=refs[ref];n=c.get("pin_count",2 if c.get("small_two_terminal") is True else None)
        if type(n) is not int or n<=0 or counts[ref]!=n:ok=False
    return result,bool(ok and result and set(counts)==expected)


def native_smd_pad_map(snapshot,evidence,design_maps):
    """Use a live same-board native CAD audit and independent fitted inventory.

    Exact source pin occurrence and anchor verified again. CAD alone cannot
    establish actual component family, pin count, population or scope.
    """
    comps=evidence.get("components",[])
    byref={_ref(c.get("ref")):c for c in comps}
    complete=bool(comps and len(byref)==len(comps) and "" not in byref
        and evidence.get("coverage",{}).get("components") is True
        and all(c.get("mount") in ("SMT","DIP") for c in comps))
    expected={r:c for r,c in byref.items() if c.get("mount")=="SMT"}
    groups={}
    for m in design_maps:
        groups.setdefault(_ref(m.get("ref")),[]).append(m)
    layers={s:snapshot.face(s,"线路") for s in ("top","bottom")}
    lookup={}
    for side,layer in layers.items():
        for geom,obj in layer.shapes:
            if not isinstance(obj,Flash):continue
            pin=_ref(obj.pin_number);ref=_ref(obj.component_ref)
            role=str(obj.aperture.pad_function).replace("_","").upper()
            if ref and pin and role in {"COMPONENTPAD","SMDPAD","BGAPAD","CONNECTORPAD","CASTELLATEDPAD"}:
                lookup.setdefault((side,ref),[]).append((geom,obj))
    out=[];used_locations=set()
    for ref,c in expected.items():
        side=c.get("side")
        n=c.get("pin_count",2 if c.get("small_two_terminal") is True else None)
        if side not in layers or type(n) is not int or n<=0 or len(groups.get(ref,[]))!=1:
            complete=False;continue
        m=groups[ref][0]
        pins=m.get("pins",[])
        try:
            if (m.get("side")!=side or m.get("mount")!="SMT" or m.get("dnp") is not False
                or math.dist(xy(c["xy"]),xy(m["anchor_xy"]))>.002
                or not isinstance(pins,list) or len(pins)!=n
                or len({_ref(p.get("pin")) for p in pins})!=n
                or len(lookup.get((side,ref),[]))!=n):raise ValueError("incomplete native mapping")
            local=[];locs=set()
            for p in pins:
                key=_ref(p.get("pin"));pos=xy(p["xy"])
                if (not key or p.get("kind")!="smd" or _ref(p.get("ref"))!=ref or p.get("side")!=side
                    or math.dist(pos,xy(p["cad_xy"]))>.002):
                    raise ValueError("identity conflict")
                loc=(side,*pos)
                if loc in used_locations or loc in locs:raise ValueError("duplicate location")
                hits=[(g,obj) for g,obj in lookup[(side,ref)] if _ref(obj.pin_number)==key
                    and math.dist((obj.center.x,obj.center.y),pos)<=1e-5 and g.covers(Point(*pos))]
                if len(hits)!=1:raise ValueError("source pad missing or nonunique")
                local.append(dict(ref=ref,pin=key,side=side,xy=list(pos),source="KiCad CAD+Gerber"))
                locs.add(loc)
            out.extend(local);used_locations.update(locs)
            if not layers[side].complete:complete=False
        except (ValueError,KeyError,TypeError,GEOSException):
            complete=False
    return out,bool(complete and out and {_ref(p["ref"]) for p in out}==set(expected))
