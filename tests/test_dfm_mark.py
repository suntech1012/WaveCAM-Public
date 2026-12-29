from clearcam.dfm_mark import declared_marks
from clearcam.dfm_focus import Snapshot
from clearcam.model import Board,Layer,Aperture,Flash,Point
def fixture(mark):
 cu=Aperture(1,"C",1,pad_function="FIDUCIALPAD" if mark else "")
 mask=Aperture(2,"C",3)
 return Board(layers=[Layer("c","顶层线路",flashes=[Flash(Point(5,5),cu)]),Layer("m","顶层阻焊",file_polarity="negative",flashes=[Flash(Point(5,5),mask)])])
def test_mark_geometry_not_identity():
 b=fixture(False)
 assert not declared_marks(b,Snapshot(b),{})
 b=fixture(True)
 f,=declared_marks(b,Snapshot(b),{})
 assert f.diameter==1 and abs(f.opening-3)<.002 and not f.complete
def test_declared_mark_coordinates():
 b=fixture(False)
 f,=declared_marks(b,Snapshot(b),{"fiducials":[{"xy":[5,5],"side":"top","scope":"single"}]})
 assert f.scope=="single" and f.diameter==1
