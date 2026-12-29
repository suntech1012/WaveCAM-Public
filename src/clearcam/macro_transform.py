"""Rigid transforms of certified flash aperture geometry.

Supports only the source macro grammars already proven exportable.
Rotation and reflection preserve analytic circles, vector strokes and polygon
vertices; they never approximate a flash as a disc or a raster trace.
"""
from dataclasses import replace
from decimal import Decimal
from functools import lru_cache

from .macro_export import polygon_record
from .parameter_macro import parameter_macro_record,certify_parameter_macro
from .panel_keepout import _ROUND


def _rotate_angle(angle,sx,sy):
    if sx==sy==-1:
        return (angle+180)%360
    return (-angle)%360 if sx!=sy else angle


@lru_cache(maxsize=8192)
def transform_macro(ap,sx,sy):
    if (sx,sy)==(1,1):
        return ap
    if sx not in (-1,1) or sy not in (-1,1):return None
    if parameter_macro_record(ap):
        records=ap.macro_records
        params=ap.macro_parameters
        if records==_ROUND:
            # Corner centres transform in the same local axes as the flash;
            # the radius is unchanged. $10 is not consumed by the grammar.
            coords=tuple(v*(sx if i%2==0 else sy) for i,v in enumerate(params[1:9]))
            out_params=(params[0],*coords,params[9])
        else:
            if len(records)!=1 or len(params)!=1:return None
            out_params=(_rotate_angle(params[0],sx,sy),)
            if sx!=sy:
                f=records[0].split(",")
                # An outline's last field remains the rotation parameter.
                # Transform decimal literals exactly, not via float rounding.
                for i in range(3,len(f)-1):
                    f[i]=format(Decimal(f[i])*(sx if (i-3)%2==0 else sy),"f")
                records=(",".join(f),)
        checked=certify_parameter_macro("verified*"+"*".join(records)+"*",out_params)
        if checked is None:return None
        records,geometry,radius=checked
        mapped=replace(ap,macro_records=records,macro_parameters=out_params,
                       macro_geometry=geometry,keepout_radius=radius,size_x=2*radius)
        return mapped if parameter_macro_record(mapped) else None
    if polygon_record(ap):
        _,pts,angle=ap.macro_geometry[0]
        out_pts=tuple((x*sx,y*sy) for x,y in pts) if sx!=sy else pts
        out_angle=_rotate_angle(angle,sx,sy)
        mapped=replace(ap,macro_geometry=(("P",out_pts,out_angle),))
        return mapped if polygon_record(mapped) else None
    return None


def macro_alternate_supported(board,mode):
    sx=1 if mode=="flip_y" else -1
    sy=1 if mode=="flip_x" else -1
    from .macro_export import is_macro
    for layer in board.layers:
        if any(is_macro(d.aperture) for d in layer.draws):
            return False
        for ap in {f.aperture for f in layer.flashes if is_macro(f.aperture)}:
            if transform_macro(ap,sx,sy) is None:return False
    return True
