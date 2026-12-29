"""Qualification for geometry-preserving polygon macro flash export."""
from functools import lru_cache
from math import isfinite

def is_macro(ap):
    return ap.shape.upper() == "MACRO" or bool(ap.macro_geometry or ap.macro_parameters)

@lru_cache(maxsize=2048)
def polygon_record(ap):
    """Only one constant, positive, strictly convex closed outline primitive."""
    if ap.shape.upper() != "MACRO" or ap.hole or ap.macro_parameters or len(ap.macro_geometry) != 1:
        return None
    atom, = ap.macro_geometry
    if len(atom) != 3 or atom[0] != "P":
        return None
    _, points, angle = atom
    if not 4 <= len(points) <= 65 or points[0] != points[-1] or not isfinite(angle):
        return None
    if any(not isfinite(a) or abs(a)>=10000 for p in points for a in p):
        return None
    def f(a):
        return format(a if abs(a) >= 0.5e-9 else 0.0, ".9f").rstrip("0").rstrip(".")
    # Validate the serialized outline. Require every edge to support the polygon
    # to reject self-crossing paths as well as collapsed/duplicate vertices.
    vertices = [(float(f(x)), float(f(y))) for x, y in points[:-1]]
    if len(set(vertices)) != len(vertices):
        return None
    sign = 0
    for i, (x,y) in enumerate(vertices):
        j = (i+1) % len(vertices)
        u,v = vertices[j]
        for k,(a,b) in enumerate(vertices):
            if k in (i,j):
                continue
            cross = (u-x)*(b-y)-(v-y)*(a-x)
            if abs(cross) <= 1e-12:
                return None
            turn = 1 if cross > 0 else -1
            if sign and sign != turn:
                return None
            sign = turn
    xy = ",".join(f(a) for p in points for a in p)
    return f"4,1,{len(vertices)},{xy},{f(angle%360)}"


@lru_cache(maxsize=2048)
def simple_outline_record(ap):
    """A single simple positive outline, including concave freeform pads.

    Gerber primitive 4 describes a closed linear polygon. Preserve ALL source
    vertices, including collinear ones; validate both original and serialized
    polygons. Kept separate from polygon_record's strictly convex DFM proof.
    """
    if (ap.shape.upper()!="MACRO" or ap.hole or ap.rotation!=0 or ap.macro_parameters
            or len(ap.macro_geometry)!=1): return None
    try:
        kind,points,angle=ap.macro_geometry[0]
        if kind!="P" or angle!=0 or not 4<=len(points)<=65 or points[0]!=points[-1]:return None
        if any(len(p)!=2 or any(type(v) not in (float,int) or not isfinite(v) or abs(v)>=10000 for v in p) for p in points):return None
        def fmt(v):
            return format(v if abs(v)>=0.5e-9 else 0.0,".9f").rstrip("0").rstrip(".")
        vertices=[tuple(float(fmt(v)) for v in p) for p in points]
        if len(set(points[:-1]))!=len(points)-1 or len(set(vertices[:-1]))!=len(vertices)-1:return None
        from shapely import Polygon
        source=Polygon(points);written=Polygon(vertices)
        if not source.is_valid or not written.is_valid or min(source.area,written.area)<=0:return None
        # Round only at writer precision; no snapping, repairing or discarding
        # vertices. The source and exported path have identical topology.
        return f"4,1,{len(points)-1},{','.join(fmt(v) for p in points for v in p)},0"
    except (TypeError,ValueError,IndexError,ArithmeticError):
        return None


@lru_cache(maxsize=2048)
def macro_record(ap):
    """Serialize fully evaluated positive composite geometry, not source code.
    Restrict composite rotations to zero and conserve every validated primitive.
    No approximation of unknown/clear primitives, malformed numerical data,
    or unspecified macro parameters.
    """
    one = polygon_record(ap) or simple_outline_record(ap)
    if one is not None:
        return one
    if (ap.shape.upper() != "MACRO" or ap.hole or ap.rotation != 0
            or ap.macro_parameters or not 2 <= len(ap.macro_geometry) <= 24):
        return None
    from dataclasses import replace
    records=[]
    def fmt(v):
        if type(v) not in (int,float) or not isfinite(v) or abs(v)>=10000:
            raise ValueError("macro numeric range")
        return format(v if abs(v)>=0.5e-9 else 0.0,".9f").rstrip("0").rstrip(".")
    try:
        for atom in ap.macro_geometry:
            if atom[-1] != 0:return None
            if atom[0]=="P":
                rec=polygon_record(replace(ap,macro_geometry=(atom,)))
                if rec is None:return None
            elif atom[0]=="C" and len(atom)==5:
                _,d,x,y,r=atom
                d,x,y=map(fmt,(d,x,y))
                if float(d)<=0:return None
                rec=f"1,1,{d},{x},{y},0"
            elif atom[0]=="R" and len(atom)==6:
                _,w,h,x,y,r=atom
                w,h,x,y=map(fmt,(w,h,x,y))
                if min(float(w),float(h))<=0:return None
                rec=f"21,1,{w},{h},{x},{y},0"
            else:return None
            records.append(rec)
        return "*".join(records)
    except (ValueError,TypeError,IndexError,ArithmeticError):
        return None
