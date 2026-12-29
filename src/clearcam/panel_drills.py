"""Lossless separation of verified native through-drills by plating AND purpose."""
from dataclasses import replace
from math import isfinite
from collections import defaultdict
from .dfm_drill_report import plating
from .dfm_nominal import serious_warnings

def split_native_through_drills(board, layer):
    if layer.kind!="钻孔" or layer.native_drill_dialect not in ("kicad_mixed","kicad_single","wavecam_single"):
        return None
    copper=[l for l in board.layers if l.kind in ("顶层线路","底层线路","内层线路")]
    n=len(copper)
    if n<2 or {l.copper_level for l in copper}!=set(range(1,n+1)):
        return None
    if any(l.file_function[:2]!=("copper",f"l{l.copper_level}") for l in copper):
        return None
    if (layer.drill_depth!="through" or layer.drill_span!=(1,n) or layer.negative
            or layer.regions or serious_warnings(layer)):
        return None
    role=layer.file_function
    if layer.native_drill_dialect=="kicad_mixed":
        if role!=("mixedplating","1",str(n)) or layer.drill_plated is not None:return None
    elif role not in (("plated","1",str(n),"pth"),("nonplated","1",str(n),"npth")):return None
    groups=defaultdict(lambda:([],[]))
    identities={}
    for seq,idx in ((layer.flashes,0),(layer.draws,1)):
        for o in seq:
            a=o.aperture
            v=plating(layer,o);purpose=layer.native_drill_function.get(a.code)
            if (type(v) is not bool or layer.native_drill_plating.get(a.code) is not v
                    or purpose not in ("via","component") or (not v and purpose=="via")
                    or a.shape!="C" or a.hole or a.macro_geometry or a.macro_parameters
                    or a.size_y not in (None,a.size_x) or not isfinite(a.size_x) or a.size_x<=0 or o.polarity!="D"):
                return None
            if idx and (o.arc or o.center is not None or o.start==o.end):return None
            points=(o.center,) if not idx else (o.start,o.end)
            if not all(isfinite(x) for p in points for x in (p.x,p.y)):return None
            key=(v,purpose)
            prev=identities.setdefault(a.code,(a.size_x,key))
            if prev!=(a.size_x,key):return None
            groups[key][idx].append(o)
    if not groups:return None
    out=[]
    for (v,purpose),(flashes,draws) in sorted(groups.items()):
        label="PTH" if v else "NPTH"
        codes={o.aperture.code for o in flashes+draws}
        out.append(replace(layer,name=layer.name.rsplit(".",1)[0]+"_"+label+"_"+purpose+".drl",
                    flashes=flashes,draws=draws,drill_plated=v,
                    file_function=("plated" if v else "nonplated","1",str(n),"pth" if v else "npth"),
                    native_drill_plating={k:v for k in codes},native_drill_function={k:purpose for k in codes},
                    native_drill_dialect="wavecam_single",reported_drill_plating={},reported_drill_through=False,
                    native_paint_order=None,render_cache=None,sim_cache=None,sim_material_cache=None,
                    _bounds_snapshot=None))
    return out
