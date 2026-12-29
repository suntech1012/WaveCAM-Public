"""Surviving component pad nominal geometry, not actual lead fit.

Compare only supported native CAD gross land declarations from an exact
current same-revision pad identity. Dimensions are rotation-invariant
envelope sizes; no inference of complete outline equality or orientation.
"""
from collections import Counter,defaultdict
import math
from shapely.errors import GEOSException
from .model import Flash
from .dfm_company import Result,CANDIDATE
from .dfm_focus import xy

_ROLES={"SMDPAD","BGAPAD","COMPONENTPAD","CONNECTORPAD","CASTELLATEDPAD"}
def _role(o):
    return str(o.aperture.pad_function).replace("_","").upper()


def native_land_dimensions(snap, inv):
    """CAD-only dimensions for this check. Never populate assembly pin maps."""
    from .dfm_cad_pad_envelope import bound_design, _pt
    from .dfm_kicad_cad import _fields, _footprint, _global
    from .dfm_legend_pad import _trust
    if not inv or inv.get("enabled") is not True or inv.get("complete") is not True:
        return []
    try:
        root, origin = bound_design(snap.board, inv)
        source = defaultdict(list)
        for side in ("top", "bottom"):
            cu = snap.face(side, "线路")
            if not _trust(cu, side, "copper", "positive"):
                continue
            for _, f in cu.shapes:
                if isinstance(f, Flash) and _role(f) in _ROLES and f.component_ref and f.pin_number:
                    pos = f.center.x, f.center.y
                    source[side, f.component_ref, f.pin_number, _pt(pos)].append((pos, _role(f)))
        pins = []
        for raw in _fields(root, "footprint"):
            fp = _footprint(raw)
            for pad in fp["pads"]:
                layers = set(pad["layers"])
                if pad["kind"] == "thru_hole" and pad["drill_present"] and "*.Cu" in layers:
                    sides, roles = ("top", "bottom"), {"COMPONENTPAD", "CONNECTORPAD", "CASTELLATEDPAD"}
                elif (pad["kind"] == "smd" and not pad["drill_present"] and "*.Cu" not in layers
                      and len(layers & {"F.Cu", "B.Cu"}) == 1):
                    sides = ("top",) if "F.Cu" in layers else ("bottom",)
                    roles = {"SMDPAD", "BGAPAD"}
                else:
                    continue
                pos = _global(fp, pad, origin)
                for side in sides:
                    matches = source.get((side, fp["ref"], pad["pin"], _pt(pos)), ())
                    if len(matches) == 1 and matches[0][1] in roles:
                        pins.append(dict(ref=fp["ref"], pin=pad["pin"], side=side, xy=matches[0][0],
                                         cad_xy=pos, cad_shape=pad["shape"], cad_size_mm=pad.get("size_mm"),
                                         cad_rratio=pad.get("rratio")))
        return [dict(pins=pins)] if pins else []
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, ArithmeticError):
        return []


def _metrics(g):
    if g.is_empty or not g.is_valid or g.area<=0:return None
    rect=g.minimum_rotated_rectangle
    if rect.geom_type!="Polygon":return None
    a=list(rect.exterior.coords)
    if len(a)!=5:return None
    d=[math.dist(a[j],a[j+1]) for j in range(4)]
    s,l=min(d),max(d)
    if not all(math.isfinite(v) and v>0 for v in (s,l,g.area,g.length)):return None
    return s,l,g.area,g.length

def _cad_shape(p):
    dims=p.get("cad_size_mm")
    if not isinstance(dims,list) or len(dims)!=2:return None
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in dims):return None
    s,l=sorted(dims);typ=p.get("cad_shape")
    if typ=="rect":area=s*l
    elif typ=="circle" and abs(s-l)<1e-8:area=math.pi*(s/2)**2
    elif typ=="oval":
        area=math.pi*(s/2)**2+s*(l-s)
    elif typ=="roundrect":
        ratio=p.get("cad_rratio")
        if type(ratio) not in (int,float) or not math.isfinite(ratio) or not 0<=ratio<=.5:return None
        radius=s*ratio
        area=s*l-(4-math.pi)*radius*radius
    else:return None
    return s,l,area

def inspect_component_pads(snap,design_maps=None):
    declared=defaultdict(list)
    for m in design_maps or ():
        for p in m["pins"]:
            try:
                pos=xy(p["xy"])
                if math.dist(pos,xy(p["cad_xy"]))>.002:continue
                declared[(p["side"],p["ref"],p["pin"])].append(p)
            except (KeyError,ValueError,TypeError):continue
    rows=[];counts=Counter();layer_complete={};limit=20000;skipped=0
    for side in ("top","bottom"):
        cu=snap.face(side,"线路");layer_complete[side]=bool(cu.complete)
        for g,o in cu.shapes:
            if not isinstance(o,Flash) or _role(o) not in _ROLES:continue
            if len(rows)>=limit:skipped+=1;continue
            try:metric=_metrics(g)
            except (ValueError,GEOSException,ArithmeticError):metric=None
            if metric is None:skipped+=1;continue
            short,long,area,perimeter=metric;pos=(o.center.x,o.center.y)
            row=dict(side=side,ref=o.component_ref,pin=o.pin_number,xy=list(pos),role=_role(o),
                     short_mm=short,long_mm=long,area_mm2=area,cad_state="no_exact_cad")
            count=declared.get((side,o.component_ref,o.pin_number),[])
            matches=[p for p in count if math.dist(pos,xy(p["xy"]))<=1e-5]
            if len(matches)==1:
                p=matches[0];shape=_cad_shape(p)
                row["cad_shape"]=p.get("cad_shape")
                if shape is None:row["cad_state"]="unsupported_or_missing_cad_size"
                else:
                    cs,cl,ca=shape
                    dim_budget=max(.005,.002*cl)
                    # Conservative numerical envelope/area comparison budget,
                    # not a company fabrication tolerance or acceptance limit.
                    area_budget=max(.0001,.002*perimeter,.002*ca)
                    row.update(cad_short_mm=cs,cad_long_mm=cl,cad_area_mm2=ca,
                               short_delta_mm=short-cs,long_delta_mm=long-cl,area_delta_mm2=area-ca,
                               numerical_dim_budget_mm=dim_budget,numerical_area_budget_mm2=area_budget)
                    if abs(short-cs)>dim_budget or abs(long-cl)>dim_budget or abs(area-ca)>area_budget:
                        row["cad_state"]="nominal_size_difference"
                    else:row["cad_state"]="nominal_envelope_area_agree"
            elif len(matches)>1:row["cad_state"]="ambiguous_cad_identity"
            counts[row["cad_state"]]+=1;rows.append(row)
    return dict(records=rows,counts=dict(counts),layer_complete=layer_complete,skipped=skipped)

def measure_component_pads(snap,design_maps=None):
    a=inspect_component_pads(snap,design_maps)
    rows=a["records"]
    if not rows:return None
    smallest=min(rows,key=lambda r:r["short_mm"]);minimum_area=min(rows,key=lambda r:r["area_mm2"])
    n=a["counts"];bad=[r for r in rows if r["cad_state"]=="nominal_size_difference"]
    if bad:
        position=bad[0]["xy"];status=CANDIDATE
    else:position=smallest["xy"];status="已实测·待补证据"
    note=(f"实际剩余铜器件焊盘源闪光 {len(rows)} 个，最小旋转外包短边 {smallest['short_mm']:.3f} mm、"
          f"对应长边 {smallest['long_mm']:.3f} mm；最小铜面积 {minimum_area['area_mm2']:.4f} mm²。"
          f"同版CAD声明外包面积一致 {n.get('nominal_envelope_area_agree',0)}，尺寸差异候选 {len(bad)}，"
          f"尺寸不支持/缺失 {n.get('unsupported_or_missing_cad_size',0)}；未精确关联 {n.get('no_exact_cad',0)+n.get('ambiguous_cad_identity',0)}。"
          f"铜层 {'完整' if all(a['layer_complete'].values()) else '不完整'}；无法测量/超限 {a['skipped']}。"
          "数值为当前名义铜面外包与面积，不验证完整轮廓旋转、实际引脚尺寸或焊接适用性；对比误差预算非制造限值。")
    return Result(status,note,tuple(position),f"最小短边 {smallest['short_mm']:.3f} mm；最小面积 {minimum_area['area_mm2']:.4f} mm²",
                  "实际引脚与焊盘尺寸匹配")
