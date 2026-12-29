from dataclasses import replace
from pathlib import Path
import pytest
from clearcam.gerber import GerberParser,parse_gerber
from clearcam.panel_keepout import _ROUND
from clearcam.parameter_macro import parameter_macro_record
from clearcam.panelize import write_gerber,build_panel,export_panel
from clearcam.panel_export_verify import verify_staged_layer
from clearcam.panelplan import PanelParams
from clearcam.project import load_directory
from clearcam.model import Aperture,Flash,Point
from test_panel_mouse_bite_geometry import board

RR_BODY="*".join(_ROUND)
RR_ARGS="0.125X-0.3X-0.4X0.3X-0.4X0.3X0.4X-0.3X0.4X0"
POLY_BODY="4,1,6,0,0,1,0,1,1,.5,.5,0,1,0,0,0,0,$1"
def parsed(body=RR_BODY,args=RR_ARGS,units="MM",name="RoundRect"):
    return GerberParser().parse(f"%FSLAX46Y46*%%MO{units}*%%AM{name}*{body}*%%ADD10{name},{args}*%D10*X5000000Y5000000D03*M02*")

@pytest.mark.parametrize("body,args",[(RR_BODY,RR_ARGS),(POLY_BODY,"90")])
def test_parameter_macros_geometry_exact_roundtrip(tmp_path,body,args):
    layer=parsed(body,args)
    ap=layer.flashes[0].aperture
    assert parameter_macro_record(ap) and ap.macro_geometry and ap.keepout_radius
    path=tmp_path/'macro.gbr'
    write_gerber(layer,path)
    assert verify_staged_layer(layer,path,function="Copper,L1,Top")['flashes']==1
    restore=parse_gerber(path).flashes[0].aperture
    assert ap.macro_records==restore.macro_records
    assert ap.macro_parameters==restore.macro_parameters
    assert ap.macro_geometry==restore.macro_geometry

@pytest.mark.parametrize("body,args,units",[
  (RR_BODY.replace("1,1,$1+$1,$2,$3","1,0,$1+$1,$2,$3"),RR_ARGS,"MM"),
  (RR_BODY,"0X-0.3X-0.4X0.3X-0.4X0.3X0.4X-0.3X0.4X0","MM"),
  ("4,1,4,0,0,1,1,0,1,1,0,0,0,$1","0","MM"),
  (RR_BODY.replace("$1+$1","$1*10"),RR_ARGS,"MM"),
])
def test_unqualified_macro_remains_blocked(tmp_path,body,args,units):
    layer=parsed(body,args,units)
    assert not parameter_macro_record(layer.flashes[0].aperture)
    with pytest.raises(ValueError,match="自定义光圈"):write_gerber(layer,tmp_path/"bad.gbr")


@pytest.mark.parametrize("body,units",[(RR_BODY+"*1,1,5,0,0","MM"),(RR_BODY,"IN")])
def test_local_positive_composites_roundtrip_and_detect_damage(tmp_path,body,units):
    # These are not qualified parameter-preserving macros; the local parser
    # evaluates every positive primitive in mm and the existing private writer
    # exports those exact primitives. The stricter staged verifier must agree.
    from clearcam.macro_export import macro_record
    from clearcam.copper import _shape
    layer=parsed(body,RR_ARGS,units)
    source=layer.flashes[0]
    assert parameter_macro_record(source.aperture) is None
    record=macro_record(source.aperture)
    assert record is not None
    path=tmp_path/"composite.gbr"
    write_gerber(layer,path)
    out=parse_gerber(path).flashes[0]
    assert record==macro_record(out.aperture)
    assert _shape(source).surface().equals(_shape(out).surface())
    assert verify_staged_layer(layer,path)["flashes"]==1
    content=path.read_text(encoding="ascii")
    atom=next(x for x in record.split("*") if x.startswith("1,1,"))
    fields=atom.split(",")
    fields[2]=str(float(fields[2])+0.001)
    assert atom in content
    path.write_text(content.replace(atom,",".join(fields),1),encoding="ascii")
    with pytest.raises(ValueError):
        verify_staged_layer(layer,path)

def test_definition_and_resolved_geometry_are_bound(tmp_path):
    layer=parsed()
    f=layer.flashes[0]
    layer.flashes[0]=replace(f,aperture=replace(f.aperture,macro_parameters=(.2,*f.aperture.macro_parameters[1:])))
    with pytest.raises(ValueError,match="自定义光圈"):write_gerber(layer,tmp_path/"bad.gbr")

@pytest.mark.parametrize("damage",["radius","definition"])
def test_changed_macro_detected_by_serialized_readback(tmp_path,damage):
    l=parsed();p=tmp_path/"macro.gbr"
    write_gerber(l,p)
    data=p.read_text()
    if damage=="radius":data=data.replace("0.125X","0.13X")
    else:data=data.replace("1,1,$1+$1,$2,$3","1,0,$1+$1,$2,$3")
    p.write_text(data)
    with pytest.raises(ValueError,match="回读校验失败"):
        verify_staged_layer(l,p,function="Copper,L1,Top")

def test_array_preserves_exact_macro_and_rotates_verified_macro(tmp_path):
    b=board()
    a=parsed().flashes[0].aperture
    b.layers[1].flashes.append(Flash(Point(10,10),a))
    p=PanelParams(cols=2,rows=2,mouse_bite_count=4)
    result=build_panel(b,p)
    files=export_panel(result,tmp_path)
    f=next(f for f in files if f.name.startswith("copper_top"))
    hits=[f for f in parse_gerber(f).flashes if f.aperture.macro_records]
    assert len(hits)==4 and all(parameter_macro_record(x.aperture)==parameter_macro_record(a) for x in hits)
    changed=build_panel(b,replace(p,alternate="turn_x"))
    assert not changed.plan.export_block_reason
    assert len({parameter_macro_record(f.aperture) for l in changed.board.layers
                for f in l.flashes if f.aperture.macro_records})==2
    (tmp_path/"turned").mkdir()
    export_panel(changed,tmp_path/"turned")

def test_reopened_generated_contour_uses_original_unit_pitch_and_physical_box(tmp_path):
    from clearcam.panel import detect_panel
    from clearcam.simulate import material_bounds
    from test_panel_contour import notch,PARAMS
    result=build_panel(notch(slot=True),PARAMS)
    export_panel(result,tmp_path)
    out=load_directory(tmp_path)
    p=detect_panel(out)
    assert (p.cols,p.rows)==(2,2)
    assert (p.pitch_x,p.pitch_y)==pytest.approx(result.plan.pitch)
    b=material_bounds(out)
    assert (b.left,b.bottom,b.right,b.top)==pytest.approx(result.plan.panel,abs=1e-6)
