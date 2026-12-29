from clearcam.copper import _shape
from clearcam.model import Region,Point
import pytest

def region(coords):return Region((tuple(Point(*p) for p in coords),))
def test_exact_vertex_touch():
    r=region([(0,0),(1,0),(1,1),(0,1),(0,0),(-1,0),(-1,-1),(0,-1),(0,0)])
    f=_shape(r)
    assert f.core.is_valid and f.core.area==2 and not f.approximate
def test_overlapping_cycles_rejected():
    r=region([(0,0),(2,0),(2,2),(0,2),(0,0),(1,-1),(1,1),(-1,1),(0,0)])
    with pytest.raises(ValueError):_shape(r)

def test_consecutive_duplicate_points_lossless():
    r=region([(0,0),(1,0),(1,0),(1,1),(0,1),(0,0),(0,0)])
    assert _shape(r).core.area==1
