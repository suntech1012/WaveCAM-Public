import pytest
from clearcam.gerber_macro import positive_macro
from clearcam.macro_export import macro_record,polygon_record
from clearcam.panelize import write_gerber
from clearcam.gerber import parse_gerber
from clearcam.model import Layer,Flash,Point
from clearcam.copper import _shape

def macro(points):
    text=",".join(str(a) for p in points for a in p)
    return positive_macro(10,"M",f"M*4,1,{len(points)-1},{text},0*",(),1.)

def test_simple_concave_outline_roundtrip(tmp_path):
    a=macro([(0,0),(2,0),(2,1),(1,1),(1,2),(0,2),(0,0)])
    assert a and polygon_record(a) is None and macro_record(a)
    f=Flash(Point(1,1),a)
    p=tmp_path/"outline.gbr"
    write_gerber(Layer("top.gtl","顶层线路",flashes=[f]),p)
    g=parse_gerber(p).flashes[0]
    assert a.macro_geometry==g.aperture.macro_geometry
    assert _shape(f).surface().equals(_shape(g).surface())

@pytest.mark.parametrize("points",[
    [(0,0),(2,2),(0,2),(2,0),(0,0)],
    [(0,0),(1,0),(2,0),(0,0)],
])
def test_invalid_polygon_still_blocked(points):
    assert macro_record(macro(points)) is None
