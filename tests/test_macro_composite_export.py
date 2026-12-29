import pytest
from dataclasses import replace
from clearcam.gerber_macro import positive_macro
from clearcam.macro_export import macro_record
from clearcam.model import Point,Flash,Layer
from clearcam.panelize import write_gerber
from clearcam.gerber import parse_gerber
from clearcam.copper import _shape

def example():
    return positive_macro(10,"M","M*1,1,.4,.1,0,0*21,1,.5,.2,0,0,0*4,1,4,0,0,.4,0,.4,.1,0,.1,0,0,0*",(),1.)

def test_composite_primitive_roundtrip(tmp_path):
    ap=example()
    assert ap and macro_record(ap)
    a=Flash(Point(12.123456,6.654321),ap,"C")
    l=Layer("top.gtl","顶层线路",flashes=[a])
    p=tmp_path/"out.gbr"
    write_gerber(l,p)
    b=parse_gerber(p).flashes[0]
    assert a.center==b.center and a.polarity==b.polarity
    assert a.aperture.macro_geometry==b.aperture.macro_geometry
    assert _shape(a).surface().equals(_shape(b).surface())

@pytest.mark.parametrize("change",[
    {"macro_parameters":(0.1,)},{"rotation":90},{"hole":0.1},
    {"macro_geometry":(("C",.1,0,0,0),("C",.1,0,0,90))},
    {"macro_geometry":(("C",0,0,0,0),("C",.1,0,0,0))},
    {"macro_geometry":(("C",.1,0,0,0),("X",1,0,0,0))},
])
def test_composite_export_guard(change):
    assert macro_record(replace(example(),**change)) is None
