"""Conservative native all-pad envelope and source identity proof.
Do not infer actual via fill or electrical net; prove the stronger condition
that no via hole approaches any component pad in either declared design.
"""
from collections import Counter
from math import dist,hypot,isfinite
from pathlib import Path
import hashlib,re
from .dfm_kicad_cad import _tree,_fields,_one,_footprint,_position,_number,_global
from .dfm_mask_bridge import fingerprint
from .dfm_drill_report import review_copper,review_drill_geometry,plating
from .model import Flash

GUARD=.002
MAX_PAIRS=500_000

def _pt(p):return tuple(round(v,6) for v in p)

def _radius(raw,p):
    w,h=p["size_mm"]
    if p["shape"] not in ("rect","roundrect","circle","oval","custom"):raise ValueError("unsupported pad")
    radius=hypot(w,h)/2
    if p["shape"]!="custom":return radius
    options=_one(raw,"options")
    anchor=_one(options,"anchor")
    if anchor[1] not in ("rect","circle") or len(anchor)!=2:raise ValueError("unknown anchor")
    primitives=_one(raw,"primitives")
    if not 1<len(primitives)<=129:raise ValueError("custom primitive count")
    for atom in primitives[1:]:
        width=_number(_one(atom,"width")[1])
        if width<0:raise ValueError("negative primitive width")
        if atom[0]=="gr_circle":
            center=tuple(map(_number,_one(atom,"center")[1:]))
            end=tuple(map(_number,_one(atom,"end")[1:]))
            if len(center)!=2 or len(end)!=2:raise ValueError("circle coordinates")
            current=hypot(*center)+dist(center,end)+width/2
        elif atom[0]=="gr_poly":
            pts=_one(atom,"pts")[1:]
            if not 3<=len(pts)<=2048 or any(len(q)!=3 or q[0]!="xy" for q in pts):raise ValueError("invalid custom poly")
            current=max(hypot(_number(q[1]),_number(q[2])) for q in pts)+width/2
        else:raise ValueError("unsupported custom primitive")
        radius=max(radius,current)
    return radius

def _flash_scoped_copper(layer):
    """Ensure non-flash source exposure is explicitly conductor, not a pad.
    The main parser has already verified ordered geometry and all layer bytes.
    Inspect raw attribute scopes because regions do not retain object tags.
    """
    from .gerber import GerberParser
    if not layer.source or layer.source.stat().st_size>32*1024*1024:return False
    if any(d.aperture.pad_function.upper()!="CONDUCTOR" for d in layer.draws):return False
    tagged=set();role="";regions=0;in_region=False
    blocks=GerberParser()._blocks(layer.source.read_text(encoding="utf-8-sig"))
    for block in blocks:
        u=block.upper()
        if u.startswith(("%TO.P,","%TO.C,")):tagged.add(u[4])
        elif u=="%TD%":tagged.clear();role=""
        elif u=="%TD.P%":tagged.discard("P")
        elif u=="%TD.C%":tagged.discard("C")
        elif u=="%TD.APERFUNCTION%":role=""
        elif u.startswith("%TA.APERFUNCTION,"):role=u.split(",")[1].strip("%")
        elif "G36"==u:
            if in_region or tagged or role!="CONDUCTOR":return False
            regions+=1;in_region=True
        elif u=="G37":
            if not in_region or tagged:return False
            in_region=False
        elif not u.startswith(("%","G04")) and tagged and (re.search(r"[XY][+-]?\d",u) or u=="D01"):
            if not u.endswith("D03") or in_region:return False
    return not in_region and regions==len(layer.regions)

def bound_design(board, inv):
    """Revalidate the confirmed source files and frame, not a cached CAD summary."""
    q = inv["all_pad_source"]
    if not q.get("board_key") or q["board_key"] != fingerprint(board):
        raise ValueError("制造源已变更")
    path = Path(q["cad_file"])
    if path.stat().st_size > 12*1024*1024:
        raise ValueError("CAD 超限")
    data = path.read_bytes()
    if len(data) > 12*1024*1024 or hashlib.sha256(data).hexdigest() != q["cad_sha"]:
        raise ValueError("原生 CAD 已变更")
    return _tree(data.decode("utf-8-sig")), tuple(q["origin"])


def prove_all_pads(board,inv,via_features):
    try:
        root,origin=bound_design(board,inv)
        copper=review_copper(board)
        # Only complete two-face through stack; no buried/inner-pad inference.
        if len(copper)!=2 or {l.copper_level for l in copper}!={1,2}:return None
        expected=Counter();source=Counter();envelopes=[];refs=set()
        for node in _fields(root,"footprint"):
            c=_footprint(node)
            if c["ref"] in refs:return None
            refs.add(c["ref"])
            # Copper graphics or footprint zones outside defined pads cannot
            # be certified by the pad envelope; refuse the complete rule.
            for item in node[1:]:
                if not isinstance(item,list) or not item or item[0]=="pad":continue
                if item[0]=="zone":
                    # Explicit KiCad rule areas (keepout) have no copper fill.
                    # Other footprint zones could contribute pad-like copper.
                    net=_one(item,"net",False)
                    if (_one(item,"keepout",False) is None or net!=["net","0"]
                            or _fields(item,"filled_polygon") or _fields(item,"fill_segments")):
                        return None
                    continue
                if item[0].startswith("fp_"):
                    layers=[s for k in ("layer","layers") for v in _fields(item,k) for s in v[1:]]
                    if any(str(l).endswith(".Cu") for l in layers):return None
            rawpads=_fields(node,"pad")
            if len(rawpads)!=len(c["pads"]):return None
            for raw,p in zip(rawpads,c["pads"]):
                layers=set(p["layers"])
                if p["kind"]=="np_thru_hole":continue
                if p["kind"]=="smd" and layers and layers<={"F.Paste","B.Paste"} and not p["drill_present"]:continue
                if p["kind"]=="smd":
                    if p["drill_present"] or len(layers&{"F.Cu","B.Cu"})!=1 or "*.Cu" in layers:return None
                    sides=("top",) if "F.Cu" in layers else ("bottom",)
                elif p["kind"]=="thru_hole":
                    if not p["drill_present"] or "*.Cu" not in layers:return None
                    sides=("top","bottom")
                else:return None
                if not p["pin"]:return None
                xy=_global(c,p,origin)
                rad=_radius(raw,p)
                if not isfinite(rad) or rad<=0:return None
                envelopes.append((xy,rad))
                for side in sides:expected[(side,c["ref"],p["pin"],_pt(xy),"smd" if p["kind"]=="smd" else "component")]+=1
        from .dfm_native_via_envelope import role,SMD_ROLES,PAD_ROLES
        for l in copper:
            side="top" if l.copper_level==1 else "bottom"
            if not _flash_scoped_copper(l):return None
            for f in l.flashes:
                r=role(f)
                if r=="VIAPAD":continue
                if r not in PAD_ROLES or not f.component_ref or not f.pin_number:return None
                kind="smd" if r in SMD_ROLES else "component"
                source[(side,f.component_ref,f.pin_number,_pt((f.center.x,f.center.y)),kind)]+=1
        if not expected or expected!=source or max(expected.values())!=1:return None
        # Raw native via inventory must bijectively match all explicitly
        # attributed original drill vias. No assumed ground or fill status.
        native_vias=Counter()
        for via in _fields(root,"via"):
            if any(isinstance(x,str) for x in via[1:]):return None
            if _one(via,"layers")[1:]!=["F.Cu","B.Cu"]:return None
            x,y,_=_position(_one(via,"at"))
            dia=_number(_one(via,"drill")[1])
            if dia<=0:return None
            native_vias[(_pt((x-origin[0],-(y-origin[1]))),round(dia,6))]+=1
        actual_vias=Counter()
        for l in review_drill_geometry(board):
            for f in l.flashes+l.draws:
                if l.native_drill_function.get(f.aperture.code)=="via":
                    if not isinstance(f,Flash) or plating(l,f) is not True:return None
                    actual_vias[(_pt((f.center.x,f.center.y)),round(f.aperture.size_x,6))]+=1
        if (not native_vias or sum(native_vias.values())!=sum(actual_vias.values())
                or max(native_vias.values())!=1 or max(actual_vias.values())!=1
                or len(native_vias)*len(actual_vias)>MAX_PAIRS):return None
        # XNC exports can be rounded to 0.001 mm. Unique bijective match
        # within 1 um magnitude; guard is twice this and applied to the
        # conservative measured clearance, not to pad classification.
        used=set()
        for xy,dia in native_vias:
            matches=[k for k in actual_vias if dist(xy,k[0])<=.001 and abs(dia-k[1])<=.001]
            if len(matches)!=1 or matches[0] in used:return None
            used.add(matches[0])
        if len(used)!=len(actual_vias):return None
        if len(via_features)!=sum(native_vias.values()) or len(envelopes)*len(via_features)>MAX_PAIRS:return None
        gap=min(hypot(x-h.point.x,y-h.point.y)-r-h.radius for (x,y),r in envelopes for h in via_features)
        if not isfinite(gap) or gap<=GUARD:return None
        return dict(pads=sum(expected.values()),via_count=sum(native_vias.values()),cad_gap=gap,guard=GUARD)
    except (OSError,ValueError,TypeError,IndexError,KeyError,AttributeError,ArithmeticError):return None
