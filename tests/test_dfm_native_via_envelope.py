import pytest
from clearcam.model import Flash,Point,Aperture
from clearcam.dfm_native_via_envelope import parts
from clearcam.dfm_pasted_pad import _gap,_exact

def test_positive_macro_circle_union_exact_minimum():
    # Two offset round primitives, nearest distance must not use an approximated union.
    f=Flash(Point(0,0),Aperture(1,'MACRO',3,1,macro_geometry=(('C',1,-1,0,0),('C',1,1,0,0))))
    h=_exact(Flash(Point(2,0),Aperture(2,'C',.5)))
    assert min(_gap(x,h) for x in parts(f))==pytest.approx(.25)

def test_macro_rotation_applies_to_offset():
    f=Flash(Point(0,0),Aperture(1,'MACRO',3,1,rotation=90,macro_geometry=(('C',1,-1,0,0),('C',1,1,0,0))))
    h=_exact(Flash(Point(0,2),Aperture(2,'C',.5)))
    assert min(_gap(x,h) for x in parts(f))==pytest.approx(.25)

def test_invalid_aperture_does_not_establish_pass():
    f=Flash(Point(0,0),Aperture(1,'MACRO',3,1,macro_geometry=(('C',-1,0,0,0),)))
    with pytest.raises(ValueError):parts(f)
