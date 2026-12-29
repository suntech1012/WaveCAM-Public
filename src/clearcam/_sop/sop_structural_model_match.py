"""Pure structural footprint candidate ranking. Never a physical fit verdict.

Native CAD local XY uses Y-down; front library footprint can be mirrored
only as required by explicitly confirmed back mounting. No scaling, no
automatic mirror search, no logical-pin collapse, no lead/body reconstruction.
"""
from math import cos,sin,radians,hypot,isfinite

EXACT_NOMINAL_MM=.002
CLOSE_CANDIDATE_MM=.05

def _point(p):
    return isinstance(p,(list,tuple)) and len(p)==2 and all(type(x) in (int,float) and isfinite(x) for x in p)

def _pads_valid(pads):
    return bool(pads) and all(_point(p.get("xy")) and p.get("kind") in ("thru_hole","np_thru_hole") and
                               isinstance(p.get("pin"),str) and type(p.get("drill")) in (int,float) and
                               isfinite(p["drill"]) and p["drill"]>0 for p in pads) and len({tuple(p["xy"]) for p in pads})==len(pads)

def bounds(points):
    if not points:return None
    if not all(map(_point,points)):raise ValueError("invalid drawing geometry")
    return [min(x for x,y in points),min(y for x,y in points),max(x for x,y in points),max(y for x,y in points)]

def transform_native_xy(point,angle,side,translation=(0,0)):
    """Known front-to-native-back mirror, then explicit rigid local rotation."""
    if not _point(point) or not _point(translation) or side not in ("top","bottom") or type(angle) not in (int,float) or not isfinite(angle):
        raise ValueError("explicit valid transform required")
    x,y=point
    if side=="bottom":y=-y
    a=radians(angle)
    return [x*cos(a)-y*sin(a)+translation[0],x*sin(a)+y*cos(a)+translation[1]]

def align_layouts(target,candidate,target_fab=(),candidate_fab=(),*,side,angles=(0,90,180,270)):
    """Rank physical site maps only. Distinct locations may have duplicate
    labels; labels are reported separately and never used as positional proof.
    Unsupported slot/shape/mount ambiguity must be filtered at input.
    """
    if side not in ("top","bottom"):raise ValueError("side unknown")
    if not _pads_valid(target) or not _pads_valid(candidate) or len(target)!=len(candidate):return []
    if sorted(p["kind"] for p in target)!=sorted(p["kind"] for p in candidate):return []
    tx=sum(p["xy"][0] for p in target)/len(target);ty=sum(p["xy"][1] for p in target)/len(target)
    result=[]
    for angle in angles:
        pos=[transform_native_xy(p["xy"],angle,side) for p in candidate]
        dx=tx-sum(p[0] for p in pos)/len(pos);dy=ty-sum(p[1] for p in pos)/len(pos)
        pairs=[];used=set()
        for p,x in zip(candidate,pos):
            q=(x[0]+dx,x[1]+dy)
            options=sorted((hypot(q[0]-v["xy"][0],q[1]-v["xy"][1]),i) for i,v in enumerate(target) if p["kind"]==v["kind"])
            if not options or len(options)>1 and abs(options[0][0]-options[1][0])<1e-8 or options[0][1] in used:break
            err,i=options[0];used.add(i);v=target[i]
            pairs.append({"candidate_pin":p["pin"],"target_pin":v["pin"],"candidate_xy_mm":p["xy"],"target_xy_mm":v["xy"],
                          "transformed_xy_mm":q,"center_error_mm":err,"candidate_recommended_drill_mm":p["drill"],
                          "target_actual_cad_drill_mm":v["drill"],"drill_delta_mm":p["drill"]-v["drill"]})
        if len(pairs)!=len(target):continue
        b0=bounds(target_fab);b1=bounds([transform_native_xy(p,angle,side,(dx,dy)) for p in candidate_fab])
        body_error=max(abs(x-y) for x,y in zip(b0,b1)) if b0 and b1 else None
        err=max(x["center_error_mm"] for x in pairs)
        result.append(dict(rotation_deg=angle,translation_mm=[dx,dy],
            mount_mirror="front local Y mirrored to bottom CAD native XY" if side=="bottom" else "front CAD native XY; no mirror",
            pairs=pairs,max_center_error_mm=err,
            rms_center_error_mm=(sum(x["center_error_mm"]**2 for x in pairs)/len(pairs))**.5,
            logical_label_disagreements=sum(x["candidate_pin"]!=x["target_pin"] for x in pairs),
            max_recommended_drill_difference_mm=max(abs(x["drill_delta_mm"]) for x in pairs),
            target_fab_bounds_mm=b0,candidate_fab_transformed_bounds_mm=b1,fab_extent_difference_mm=body_error,
            layout_class=layout_class(err),production_approved=False,animation_allowed=False))
    return result

def layout_class(error):
    if not isinstance(error,(int,float)) or not isfinite(error) or error<0:raise ValueError("invalid error")
    if error<=EXACT_NOMINAL_MM:return "exact_nominal_layout_candidate"
    if error<=CLOSE_CANDIDATE_MM:return "close_nominal_layout_candidate"
    return "nearest_but_pad_layout_mismatch"

def order_key(row):
    """Prefer nominal physical geometry, explicit orientation evidence,
    projected Fab shape only, then wiring label agreement. Never approve fit.
    """
    err=row["max_center_error_mm"]
    orientation=row.get("orientation_match") # None unknown; not inferred as true
    fab=row.get("fab_extent_difference_mm")
    return (err>CLOSE_CANDIDATE_MM,err>EXACT_NOMINAL_MM,
            orientation is False,err,fab if fab is not None else float("inf"),
            row.get("logical_label_disagreements",100000),
            row.get("footprint",""))

def ranked(rows,limit=3):
    if type(limit) is not int or not 1<=limit<=20:raise ValueError("bounded candidate count")
    return sorted(rows,key=order_key)[:limit]
