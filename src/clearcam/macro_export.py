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
