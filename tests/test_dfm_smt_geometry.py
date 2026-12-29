import math
from clearcam.dfm_smt_geometry import inspect_stencil
from clearcam.model import Aperture,Board,Layer,Point,Flash
def fixture():
 ap=Aperture(10,"R",2,1)
 return Board(layers=[Layer("top-copper","顶层线路",flashes=[Flash(Point(3,3),ap)]),
  Layer("top-paste","顶层钢网",flashes=[Flash(Point(3,3),ap),Flash(Point(8,8),ap)])])
def test_stencil_exact_nominal_geometry():
 f,=inspect_stencil(fixture(),.1)
 assert f.count==2 and f.complete and f.uncovered_count==1
 assert math.isclose(f.min_area_mm2,2) and math.isclose(f.min_area_ratio,2/6/.1)
 assert f.min_coverage==0
def test_stencil_missing_thickness():
 f,=inspect_stencil(fixture())
 assert f.min_area_ratio is None
