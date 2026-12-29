"""Rigid macro transform witnesses, side-role and unsafe multi-layer protection."""
from dataclasses import replace
from math import cos,sin,pi
from pathlib import Path
import pytest
import shapely as sh
from shapely.affinity import affine_transform,rotate
from clearcam.macro_transform import transform_macro
from clearcam.macro_export import polygon_record
from clearcam.parameter_macro import parameter_macro_record
from clearcam.model import Aperture,Flash,Draw,Layer,Point
from clearcam.panelplan import PanelParams,plan_panel
from clearcam.panelize import build_panel,export_panel,write_gerber
from clearcam.gerber import parse_gerber
from clearcam.project import load_directory
from test_parameter_macro_export import parsed,RR_BODY,RR_ARGS,POLY_BODY
from test_panel_contour import notch,PARAMS

def geometry(ap):
    # Independent closed-form positive primitive union, not QPainter rendering
    # or writer parameter transforms.
    parts=[]
    for atom in ap.macro_geometry:
        if atom[0]=="P":
            _,points,angle=atom
            parts.append(rotate(sh.Polygon(points),angle,origin=(0,0)))
        elif atom[0]=="C":
            _,diam,x,y,angle=atom
            parts.append(rotate(sh.Point(x,y).buffer(diam/2,quad_segs=64),angle,origin=(0,0)))
        else:
            _,w,h,x,y,angle=atom
            parts.append(rotate(sh.box(x-w/2,y-h/2,x+w/2,y+h/2),angle,origin=(0,0)))
    return sh.union_all(parts)

@pytest.mark.parametrize("kind",["RoundRect","FreePoly","ConstantPolygon"])
@pytest.mark.parametrize("sx,sy",[(-1,-1),(-1,1),(1,-1)])
def test_rigid_macro_geometry_and_preserved_readback(kind,sx,sy,tmp_path):
    if kind=="RoundRect":
        # Off-origin asymmetric centres: reflection cannot be mistaken for
        # simply swapping the flash centre or preserving the old aperture.
        ap=parsed(RR_BODY,"0.13X-0.3X-0.15X0.6X-0.15X0.6X0.55X-0.3X0.55X0").flashes[0].aperture
    elif kind=="FreePoly":
        ap=parsed(POLY_BODY,"37").flashes[0].aperture
    else:
        ap=Aperture(10,"MACRO",2.,macro_geometry=(("P",((0.,0.),(1.,0.),(.3,.8),(0.,0.)),23.),))
        assert polygon_record(ap)
    mapped=transform_macro(ap,sx,sy);assert mapped is not None
    expected=affine_transform(geometry(ap),[sx,0,0,sy,0,0])
    actual=geometry(mapped)
    assert expected.hausdorff_distance(actual)<1e-9
    assert expected.symmetric_difference(actual).area<1e-9
    layer=Layer("macro.gbr","顶层线路",flashes=[Flash(Point(6,8),mapped)])
    out=tmp_path/"macro.gbr";write_gerber(layer,out)
    restored=parse_gerber(out).flashes[0].aperture
    assert geometry(restored).hausdorff_distance(expected)<1e-8

@pytest.mark.parametrize("mode",["flip_x","flip_y"])
def test_dual_layer_true_flip_routes_copper_and_macro_to_opposite_side(tmp_path,mode):
    b=notch(slot=True)
    ap=parsed(POLY_BODY,"37").flashes[0].aperture
    for layer in b.layers:
        if layer.kind=="顶层线路":
            layer.copper_level=1
            layer.flashes.append(Flash(Point(8,8),ap))
        if layer.kind=="底层线路":layer.copper_level=2
    p=replace(PARAMS,alternate=mode)
    result=build_panel(b,p)
    assert result.plan.route_proof and not result.plan.export_block_reason
    paths=export_panel(result,tmp_path)
    top=next(l for l in load_directory(tmp_path).layers if l.kind=="顶层线路")
    bottom=next(l for l in load_directory(tmp_path).layers if l.kind=="底层线路")
    assert top.copper_level==1 and bottom.copper_level==2
    assert len([f for f in top.flashes if f.aperture.macro_records])==2
    hits=[f for f in bottom.flashes if f.aperture.macro_records]
    assert len(hits)==2
    sx,sy=(-1,1) if mode=="flip_x" else (1,-1)
    expected=geometry(transform_macro(ap,sx,sy))
    assert all(geometry(f.aperture).hausdorff_distance(expected)<1e-8 for f in hits)

def test_multilayer_flip_stays_blocked_without_stack_symmetry_and_unknown_macro_blocks():
    b=notch()
    b.layers.append(Layer("inner.gbr","内层线路",flashes=[Flash(Point(5,5),Aperture(11,"C",.5))]))
    p=replace(PARAMS,alternate="flip_x")
    plan=plan_panel(b,p)
    assert plan.export_block_reason and "多层" in plan.export_block_reason
    b=notch()
    b.layers[1].flashes.append(Flash(Point(8,8),Aperture(15,"MACRO",.01,macro_name="unknown",keepout_radius=.4)))
    plan=plan_panel(b,replace(PARAMS,alternate="turn_x"))
    assert "自定义" in plan.export_block_reason and not plan.route_proof
