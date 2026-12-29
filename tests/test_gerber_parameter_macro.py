import math
import pytest

from clearcam.gerber import GerberParser
from clearcam.gerber_macro import positive_macro
from clearcam.copper import _shape
from clearcam.model import Flash, Point
from clearcam.project import load_files


def make(body,ad="1X2",unit="MM"):
    return "%FSLAX24Y24*%%MO"+unit+"*%%AMM*"+body+"%%ADD10M,"+ad+"*%D10*X000000Y000000D03*M02*"


def test_roundrect_parameter_geometry():
    # Box around a 2x4 mm center rectangle, radius .5 mm, 4 edge strips and circles.
    macro=("4,1,4,-$2,-$3,$2,-$3,$2,$3,-$2,$3,-$2,-$3,0*"
           "1,1,$1+$1,-$2,-$3*1,1,$1+$1,$2,-$3*"
           "1,1,$1+$1,$2,$3*1,1,$1+$1,-$2,$3*"
           "20,1,$1+$1,-$2,-$3,$2,-$3,0*20,1,$1+$1,$2,-$3,$2,$3,0*"
           "20,1,$1+$1,$2,$3,-$2,$3,0*20,1,$1+$1,-$2,$3,-$2,-$3,0*")
    l=GerberParser().parse(make(macro,"0.5X1X2"))
    f=l.flashes[0]; a=f.aperture
    assert len(a.macro_geometry)==9 and not a.macro_parameters
    g=_shape(f).surface()
    assert g.bounds==pytest.approx((-1.5,-2.5,1.5,2.5),abs=0.001)
    # Minkowski area of width 2, height 4 and .5 mm circular radius.
    assert g.area==pytest.approx(8+12*.5+math.pi*.25,abs=0.012)


def test_macro_inch_only_scales_coordinates_not_angle():
    l=GerberParser().parse(make("20,1,$1,0,0,$2,0,$3*","0.05X0.1X90","IN"))
    ap=l.flashes[0].aperture
    assert ap.macro_geometry[0][2]==90
    g=_shape(l.flashes[0]).surface()
    assert g.bounds==pytest.approx((-0.635,0.,0.635,2.54),abs=1e-8)


def test_assignment_and_arithmetic_are_bounded():
    ap=positive_macro(1,"M","M*$2=$1x2*1,1,$2/2,0,0*",(.1,),1.)
    assert ap is not None and ap.macro_geometry[0][1]==pytest.approx(.1)


@pytest.mark.parametrize("body",[
    "M*1,0,1,0,0*",  # negative exposure unsupported
    "M*20,1,0.1,0,0,0,0,0*", # degenerate vector
    "M*1,1,$99,0,0*", # undefined parameter
    "M*1,1,1/0,0,0*",
    "M*1,1,2**8,0,0*",
    "M*1,1,__import__('os'),0,0*",
    "M*5,1,8,0,0,1,0*", # unsupported primitive
])
def test_malformed_or_unsupported_macro_returns_none(body):
    assert positive_macro(1,"M",body,(1,),1.) is None


def test_macro_positive_flash_can_be_measured_and_rewritten(tmp_path):
    p=tmp_path/"top.gtl"
    p.write_text(make("1,1,$1,0,0*1,1,$1,$2,0*","0.1X0.2"),encoding="utf8")
    b=load_files([p])
    assert not b.preview_only_reason and not b.production_export_reason
    assert len(b.layers[0].flashes[0].aperture.macro_geometry)==2
    from clearcam.panelize import write_gerber
    from clearcam.gerber import parse_gerber
    out=tmp_path/"preserved.gbr"
    write_gerber(b.layers[0],out)
    reread=parse_gerber(out)
    assert reread.flashes[0].aperture.macro_geometry==b.layers[0].flashes[0].aperture.macro_geometry
    assert _shape(reread.flashes[0]).surface().equals(_shape(b.layers[0].flashes[0]).surface())


def test_unknown_macro_retains_dfm_block_and_warning(tmp_path):
    p=tmp_path/"top.gtl"
    p.write_text(make("1,0,$1,0,0*","0.1"),encoding="utf8")
    b=load_files([p])
    assert b.preview_only_reason and b.production_export_reason
    assert any("未完整解析" in w for l in b.layers for w in l.warnings)
