"""Strict millimetre-only passthrough for verified KiCad aperture definitions.

Only the positively exposed rounded rectangle and single rotated outline
families whose exact grammar is supported here can be passed through.
Never evaluate arbitrary macro expressions or trust a macro's name.
"""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from math import hypot,isfinite
import re
from .panel_keepout import _ROUND, macro_radius

NUM = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)\Z")

def _num(s):
    if not NUM.fullmatch(s):
        raise ValueError("unsupported macro number")
    n = float(s)
    if not isfinite(n) or abs(n)>=10000:
        raise ValueError("macro number out of range")
    return n

@lru_cache(maxsize=8192)
def certify_parameter_macro(definition: str, params: tuple[float,...], scale=1.0):
    """Return original non-comment records, exact analytic primitives, bound."""
    if scale!=1 or not params or not all(isfinite(v) and abs(v)<10000 for v in params):
        return None
    records=tuple(r.strip() for r in definition.split("*")[1:]
                  if r.strip() and not r.strip().startswith(("0 ","0,")))
    try:
        from shapely.geometry import Polygon
        radius=macro_radius(definition,params,scale)
        if radius is None or not 0<radius<10000:
            return None
        if records==_ROUND and len(params)==10 and params[0]>0:
            r=params[0]
            corners=tuple(zip(params[1:9:2],params[2:9:2]))
            ring=corners+(corners[0],)
            poly=Polygon(ring)
            # A positive convex body and nonzero flat-ended vector strokes.
            if not poly.is_valid or not poly.area>0 or poly.symmetric_difference(poly.convex_hull).area>1e-12:
                return None
            atoms=[("P",ring,0.)]
            atoms.extend(("C",2*r,x,y,0.) for x,y in corners)
            for (ax,ay),(bx,by) in zip(ring,ring[1:]):
                length=hypot(bx-ax,by-ay)
                if length<=0:
                    return None
                nx,ny=-(by-ay)*r/length,(bx-ax)*r/length
                pts=((ax+nx,ay+ny),(bx+nx,by+ny),(bx-nx,by-ny),(ax-nx,ay-ny),(ax+nx,ay+ny))
                atoms.append(("P",pts,0.))
            return records,tuple(atoms),radius
        if len(records)==len(params)==1:
            fields=records[0].split(",")
            if fields[:2]!=["4","1"] or fields[-1]!="$1":
                return None
            count=int(fields[2])
            vals=tuple(_num(s) for s in fields[3:-1])
            if not 3<=count<=256 or len(vals)!=2*(count+1) or vals[:2]!=vals[-2:]:
                return None
            points=tuple(zip(vals[::2],vals[1::2]))
            # Some KiCad outlines repeat their closing vertex. Keep it verbatim
            # in output; validity is tested on the actual filled path.
            p=Polygon(points)
            if not p.is_valid or not p.area>0:
                return None
            return records,(("P",points,params[0]),),radius
    except (ValueError,IndexError,ImportError,OverflowError):
        return None
    return None

def parameter_macro_record(ap):
    """Re-qualify the stored source body and parameters before every write."""
    if ap.shape.upper()!="MACRO" or ap.hole or not ap.macro_records or not ap.macro_parameters:
        return None
    info=certify_parameter_macro("source*"+"*".join(ap.macro_records)+"*",ap.macro_parameters)
    if info is None or info[0]!=ap.macro_records or info[1]!=ap.macro_geometry or info[2]!=ap.keepout_radius:
        return None
    args="X".join(format(Decimal(str(v)),"f") for v in ap.macro_parameters)
    return "*".join(info[0]),args
