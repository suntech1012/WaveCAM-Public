import pytest
from clearcam.model import Layer,Region,Point,Flash,Aperture
from clearcam.copper import build_copper,Components
from clearcam.dfm import _layer_rings

def region(points,polarity="D"):
 return Region((tuple(Point(*p) for p in points),),polarity)

# A zero-area spur advances and returns along exactly the same edge.
SPUR=[(0,0),(4,0),(4,4),(0,4),(0,0),(-1,0),(0,0)]
def test_strict_still_rejects_and_candidate_has_exact_area():
 l=Layer("top","顶层线路",regions=[region(SPUR)])
 strict=build_copper(l)
 assert strict.error and strict.advisory_retraces==0
 adv=build_copper(l,advisory_retraces=True)
 assert adv.error is None and adv.advisory_retraces==1
 assert adv.features[0].approximate and adv.features[0].core.area==pytest.approx(16)
 assert build_copper(l).error==strict.error

@pytest.mark.parametrize("pts",[
 [(0,0),(4,4),(0,4),(4,0),(0,0)], # bow tie
 [(0,0),(4,0),(4,4),(0,4),(0,0),(2,2),(0,0),(2,2),(0,0)], # repeated directed edges
 [(0,0),(4,0),(4,4),(0,4),(0,0),(5,4),(0,0)], # bridge crosses boundary
])
def test_ambiguous_or_intersecting_not_recovered(pts):
 l=Layer("top","顶层线路",regions=[region(pts)])
 assert build_copper(l,advisory_retraces=True).error

def test_clear_retrace_never_recovered():
 l=Layer("top","顶层线路",regions=[region(SPUR,"C")])
 assert build_copper(l,advisory_retraces=True).error

def test_candidate_never_reaches_configured_check():
 top=Layer("top","顶层线路",regions=[region(SPUR)],copper_level=1)
 bottom=Layer("bottom","底层线路",flashes=[Flash(Point(2,2),Aperture(3,"R",4,4))],copper_level=2)
 d=Layer("drill","钻孔",flashes=[Flash(Point(2,2),Aperture(1,"C",1))],drill_plated=True,
     drill_span=(1,2),drill_depth="through",file_function=("plated","1","2","pth"))
 emits=[];checks=[]
 _layer_rings([top,bottom],[d],lambda l:Components(build_copper(l)),lambda *args:emits.append(args),lambda *args:checks.append(args))
 assert len(emits)==1 and emits[0][0]=="待复核" and "非法回桥" in emits[0][1]
 assert emits[0][-1]==pytest.approx(1.5)
 assert len(checks)==1 and "bottom" in checks[0][1]
