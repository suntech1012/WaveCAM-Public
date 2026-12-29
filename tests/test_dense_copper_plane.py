"""Regression for dense source copper contours; no repair or tolerance."""
import pytest
from clearcam.copper import _region
from clearcam.model import Point, Region
from shapely import Point as XY

def rect(x,y,w,h):
    return tuple(Point(*p) for p in [(x,y),(x+w,y),(x+w,y+h),(x,y+h),(x,y)])

def test_dense_plane_preserves_all_600_holes():
    outer=rect(0,0,61,41)
    holes=tuple(rect(1+2*i,1+2*j,1,1) for i in range(30) for j in range(20))
    g=_region(Region((outer,)+holes,"D")).core
    assert g.is_valid and g.area==pytest.approx(61*41-600)
    assert len(g.interiors)==600
    assert not any(g.covers(XY(1.5+2*i,1.5+2*j)) for i in range(30) for j in range(20))
    assert g.covers(XY(0.5,0.5))

def test_dense_plane_parity_nested_island():
    g=_region(Region((rect(0,0,10,10),rect(2,2,6,6),rect(3,3,1,1)),"D")).core
    assert g.area==65 and g.covers(XY(3.5,3.5)) and not g.covers(XY(5,5))

@pytest.mark.parametrize("contours",[
    (rect(0,0,10,10),rect(1,1,3,3),rect(3,3,3,3)),
    (rect(0,0,10,10),rect(0,1,2,2)),
])
def test_crossing_or_touching_contours_remain_blocked(contours):
    with pytest.raises(ValueError):
        _region(Region(contours,"D"))
