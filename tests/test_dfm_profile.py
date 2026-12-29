import pytest
from clearcam.model import Board,Layer,Point,Aperture,Draw,Flash
from clearcam.dfm_profile import validated_profile
from clearcam.dfm_nominal import nominal_contours
from clearcam.dfm import rectangle

def frame(x=0,y=0):
    coords=[(x,y),(x+10,y),(x+10,y+10),(x,y+10),(x,y)]
    return Layer("mechanical","其他",draws=[Draw(Point(*a),Point(*b),Aperture(1,"C",.01)) for a,b in zip(coords,coords[1:])])

def test_confirmed_independent_profile_not_source_change():
    a=frame();old=Layer("bad","板框",draws=a.draws[:2])
    b=Board(layers=[old,a])
    assert nominal_contours(b) is None
    b.confirmed_dfm_profile=validated_profile(b,a)
    assert nominal_contours(b) and rectangle(b)==(0,10,0,10)
    assert a.kind=="其他" and b.layers[0] is old
    b.confirmed_dfm_profile=None
    assert nominal_contours(b) is None

def test_open_or_wrong_coordinate_rejected():
    l=frame();l.draws.pop()
    with pytest.raises(ValueError):validated_profile(Board(),l)
    cu=Layer("cu","顶层线路",flashes=[Flash(Point(100,100),Aperture(2,"C",1))])
    with pytest.raises(ValueError):validated_profile(Board(layers=[cu]),frame())
