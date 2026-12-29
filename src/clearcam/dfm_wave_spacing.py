"""Package-specific wave-side pad and body spacing from verified linked data.
Limits are external, not embedded corporate standards. Distances are mm."""
from collections import Counter, defaultdict
from itertools import combinations
from shapely import STRtree
from shapely.ops import unary_union
from shapely.errors import GEOSException
from .dfm_focus import _poly, xy, positive
from .dfm_pinmap import _pad_index, _pad_at, _ref
from .dfm_company import Result, CANDIDATE

PACKAGES=("CHIP_0603","CHIP_0805","CHIP_1206","CHIP_GT1206","SOT","TANTALUM_SMALL","TANTALUM_LARGE","SOIC")
# Keep profile keys generic, separate from proprietary numeric values.
SAME_KEYS={f"wave_same_{p.lower()}_{k}" for p in PACKAGES for k in ("pad","body") if not(p=="SOIC" and k=="body")}
MIXED_KEYS={f"wave_mixed_{a.lower()}_{b.lower()}" for a,b in combinations(PACKAGES,2)}
SPACING_KEYS=SAME_KEYS|MIXED_KEYS|{"smt_same","smt_mixed_height_factor","smt_manual","connector_recommended"}

def _confirmed_assembly(e):
    items=e.get("components",[])
    refs=Counter(_ref(x.get("ref")) for x in items)
    return bool(items and e.get("coverage",{}).get("components") is True and
                all(k and v==1 for k,v in refs.items()) and
                all(x.get("mount") in ("SMT","DIP") and x.get("side") in ("top","bottom") for x in items))

def _mapped_pads(snap,e,side,components):
    index=_pad_index(snap,side)
    groups=defaultdict(list)
    for p in e.get("smd_pads",[]):
        if p.get("side")==side:groups[_ref(p.get("ref"))].append(p)
    out={}
    for c in components:
        ref=_ref(c.get("ref")); records=groups[ref]
        pins=[_ref(p.get("pin")) for p in records]
        if not records or "" in pins or len(set(pins))!=len(pins):continue
        try:
            shapes=[_pad_at(index,xy(p["xy"])) for p in records]
            if any(g is None for g in shapes):continue
            out[ref]=unary_union(shapes)
        except (KeyError,ValueError,TypeError,GEOSException):continue
    return out, bool(index[0].complete and e.get("coverage",{}).get("smd_pads") is True),index[0].approximation_mm

def _pairs(records,geom,limits,error=0):
    """STRtree candidate scan with exact nearest group distances and limit proof."""
    if len(records)<2:return [],[],0
    trees=defaultdict(list)
    for c in records:
        ref=_ref(c.get("ref"))
        if ref in geom:trees[c["wave_class"]].append((c,geom[ref]))
    measured=[];bad=[];checked=0
    for group_a,group_b,limit in limits:
        a,b=trees[group_a],trees[group_b]
        if not a or not b or group_a==group_b and len(a)<2:continue
        tree=STRtree([g for _,g in b])
        before=len(measured)
        for i,(comp,g) in enumerate(a):
            # Query nearest other (group A!=B) or all in maximum limit range.
            ids=tree.query(g,predicate="dwithin",distance=limit+error+1e-8)
            for j in ids:
                j=int(j)
                if group_a==group_b and j<=i:continue
                c,h=b[j];d=g.distance(h)
                item=(d,limit,xy(comp["xy"]),_ref(comp["ref"]),_ref(c["ref"]))
                checked+=1
                if checked>300000:raise ValueError("波峰焊邻域候选过多")
                measured.append(item)
                if d+error<limit:bad.append(item)
            # Keep actual minimum even if all pairs are farther than limit.
            if not len(ids) and group_a!=group_b:
                j=int(tree.nearest(g));c,h=b[j]
                measured.append((g.distance(h),limit,xy(comp["xy"]),_ref(comp["ref"]),_ref(c["ref"])))
        if group_a==group_b and len(measured)==before:
            from .dfm_focus import _min_pairs
            v=_min_pairs([(g,c) for c,g in a])
            if v:
                d,_,i,j=v;ca,cb=a[i][0],a[j][0]
                measured.append((d,limit,xy(ca["xy"]),_ref(ca["ref"]),_ref(cb["ref"])))
    return measured,bad,checked

def wave_spacing(snap,e,t,side,mixed=False):
    """Table6/7 same-face wave-soldered SMT; mixed TH table not assumed."""
    if side not in ("top","bottom") or not e.get("components"):return None
    allparts=e["components"]
    targets=[c for c in allparts if c.get("side")==side and c.get("mount")=="SMT"]
    known=[c for c in targets if c.get("wave_class") in PACKAGES]
    if not known:return None
    bodies={}
    for c in known:
        try:bodies[_ref(c.get("ref"))]=_poly(c)
        except (TypeError,KeyError,ValueError,GEOSException):continue
    pads,pad_complete,error=_mapped_pads(snap,e,side,known)
    if mixed:
        # Table 7 does not disambiguate metric in extracted text; show both
        # actual distances as candidates without claiming formal compliance.
        # THT asymmetric table cells need explicit engineering resolution.
        pairs=[(a,b,t[f"wave_mixed_{a.lower()}_{b.lower()}"]) for a,b in combinations(PACKAGES,2)]
        pad_limits=body_limits=pairs
    else:
        pad_limits=[(a,a,t[f"wave_same_{a.lower()}_pad"]) for a in PACKAGES]
        body_limits=[(a,a,t[f"wave_same_{a.lower()}_body"]) for a in PACKAGES if a!="SOIC"]
    pm,pb,_=_pairs(known,pads,pad_limits,2*error)
    bm,bb,_=_pairs(known,bodies,body_limits)
    if not pm and not bm:return None
    def minimum(rows):
        return min(rows,key=lambda x:x[0]) if rows else None
    def text(r):
        return f"{r[0]:.3f}/{r[1]:g} mm ({r[3]}–{r[4]})" if r else "未测"
    p,b=minimum(pm),minimum(bm)
    misses=[]
    if not _confirmed_assembly(e) or len(known)!=len(targets):misses.append("完整波峰焊面器件及明确封装类别")
    if not pad_complete or len(pads)!=len(known):misses.append("完整对应焊盘几何")
    if len(bodies)!=len(known):misses.append("实际本体外形")
    if mixed:misses.append("混合通孔类别与表7测距口径、非波峰焊贴装及手工/MELF规则")
    else:misses.append("普通 SMT 贴装距离及工艺例外另核")
    bad=pb+bb; q=min(bad,key=lambda x:x[0]-x[1]) if bad else p or b
    return Result(CANDIDATE if bad else "已实测·待补证据",
       f"实际同面封装组；焊盘低于限值 {len(pb)} 对，本体低于限值 {len(bb)} 对。待核："+ "、".join(misses),
       q[2],f"焊盘 {text(p)}；本体 {text(b)}","各封装类别名义最短净距")

def connector_spacing(e,limit):
    """Independent connector-to-SMD planar recommendation, never a whole-clause approval."""
    items=e.get("components",[])
    if not items:return None
    best=None;bad=0;checked=0
    for side in ("top","bottom"):
        cs=[c for c in items if c.get("side")==side and c.get("family")=="connector"]
        smt=[c for c in items if c.get("side")==side and c.get("mount")=="SMT" and c.get("family")!="connector"]
        if not cs or not smt:continue
        try:
            bodies=[_poly(c) for c in smt];tree=STRtree(bodies)
            for c in cs:
                g=_poly(c);j=int(tree.nearest(g));d=g.distance(bodies[j]);checked+=1
                if best is None or d<best[0]:best=(d,xy(c["xy"]),_ref(c["ref"]),_ref(smt[j]["ref"]))
                bad+=len(tree.query(g,predicate="dwithin",distance=max(0,limit-1e-8)))
        except (ValueError,TypeError,KeyError,GEOSException):continue
    if best is None:return None
    return Result("已实测·待补证据",f"连接器附近建议避让：{checked} 个连接器，{bad} 对近邻候选；建议检查装配干涉。限高、易损器件保护、实际结构仍需核。",best[1],f"{best[0]:.3f} mm ({best[2]}–{best[3]})",f"建议≥{limit:g} mm")


def smt_spacing(e,t,kind=None):
    """Original ordinary-SMT subcondition: conservative neighbourhood height bound.
    A pair below a proved lower bound is a candidate. A pair between that bound
    and the upper bound needs more context, never an invented neighbourhood.
    """
    items=e.get("components",[])
    if not items:return None
    measured=[];bad=[];uncertain=0;unknown=0;visits=0
    for side in ("top","bottom"):
        records=[]
        for c in items:
            if c.get("mount")!="SMT" or c.get("side")!=side:continue
            try:records.append((c,_poly(c),positive(c["height"])))
            except (KeyError,ValueError,TypeError,GEOSException):unknown+=1
        if len(records)<2:continue
        by_height=[v[2] for v in records]
        upper=t["smt_same"]+t["smt_mixed_height_factor"]*(max(by_height)-min(by_height))
        search=max(upper,t["smt_manual"])
        geoms=[v[1] for v in records];tree=STRtree(geoms)
        for i,(a,g,h1) in enumerate(records):
            for j in tree.query(g,predicate="dwithin",distance=search+1e-8):
                j=int(j)
                if j<=i:continue
                visits+=1
                if visits>300000:raise ValueError("SMT 邻域数量过大")
                b,k,h2=records[j];d=g.distance(k)
                ma,mb=a.get("material"),b.get("material")
                same=bool(ma and mb and ma==mb)
                # Exact material identity establishes same component type.
                # An unlike family establishes different type; different part
                # numbers within one family alone do not establish this.
                fa,fb=a.get("family"),b.get("family")
                unlike=bool(fa and fb and fa!=fb and "other" not in (fa,fb))
                if (kind=="same" and not same) or (kind=="mixed" and not unlike):
                    continue
                lo=t["smt_same"]
                hi=lo if same else upper
                if unlike:lo+=t["smt_mixed_height_factor"]*abs(h1-h2)
                methods=(a.get("assembly_method"),b.get("assembly_method"))
                if "manual" in methods:lo=max(lo,t["smt_manual"]);hi=max(hi,t["smt_manual"])
                elif methods!=("machine","machine"):hi=max(hi,t["smt_manual"]);uncertain+=1
                item=(d,lo,hi,xy(a["xy"]),_ref(a["ref"]),_ref(b["ref"]))
                measured.append(item)
                if d+1e-8<lo:bad.append(item)
                elif d<hi+1e-8:uncertain+=1
        # Exact minimum of the applicable population, including distances
        # above the search bound. Avoid mixing unlike/same rows or class guesses.
        from .dfm_focus import _min_pairs
        groups=defaultdict(list)
        if kind=="same":
            for c,g,h in records:
                if c.get("material"):groups[c["material"]].append((g,c))
            pairgroups=[(v,None) for v in groups.values() if len(v)>1]
        elif kind=="mixed":
            for c,g,h in records:
                if c.get("family") and c["family"]!="other":groups[c["family"]].append((g,c))
            if len(groups)>64:raise ValueError("未确认的器件分类过多")
            pairgroups=list(combinations(groups.values(),2))
        else:
            pairgroups=[([(g,c) for c,g,h in records],None)]
        for first,second in pairgroups:
            near=_min_pairs(first,second)
            if near:
                d,_,i,j=near;a=first[i][1];b=(first if second is None else second)[j][1]
                measured.append((d,t["smt_same"],search,xy(a["xy"]),_ref(a["ref"]),_ref(b["ref"])))
    if not measured:return None
    q=min(bad,key=lambda x:x[0]-x[1]) if bad else min(measured,key=lambda x:x[0])
    return Result(CANDIDATE if bad else "已实测·待补证据",
        f"普通SMT本体净距实测；低于已证明下界 {len(bad)} 对；类型或近邻高度/工艺不明确 {uncertain} 对；外形缺失 {unknown} 个。MELF钢网扩展、邻域范围及工艺例外另核。",
        q[3],f"{q[0]:.3f} mm ({q[4]}–{q[5]})",f"当前对应下界≥{q[1]:g} mm")
