
import pytest
from clearcam.model import Board,Layer,Flash,Draw,Aperture,Point
from clearcam.copper import build_copper,Components

from clearcam.dfm_drill_report import review_drill_geometry,verified_native_slots,native_mixed_through
from clearcam.dfm import circles

def slot(x1=-1,x2=1,y=0,radius=.5):
 return Draw(Point(x1,y),Point(x2,y),Aperture(2,"C",radius*2))

def test_slot_exact_round_pen_reserve():
 l=Layer("copper","顶层线路",draws=[Draw(Point(-1,0),Point(1,0),Aperture(5,"C",2))])
 gap,reason=Components(build_copper(l)).slot_ring(slot())
 assert gap==pytest.approx(.5) and not reason

def test_slot_rect_reserve_at_axis_end():
 l=Layer("copper","顶层线路",flashes=[Flash(Point(0,0),Aperture(5,"R",3.5,2))])
 gap,reason=Components(build_copper(l)).slot_ring(slot())
 assert gap==pytest.approx(.25) and not reason

def test_slot_offset_has_no_false_continuous_ring():
 l=Layer("copper","顶层线路",flashes=[Flash(Point(0,0),Aperture(5,"R",2,1))])
 gap,reason=Components(build_copper(l)).slot_ring(slot(x1=-1,x2=1))
 assert reason and gap==0

def test_slot_uncertain_other_components():
 l=Layer("copper","顶层线路",flashes=[Flash(Point(-1,0),Aperture(5,"C",1)),Flash(Point(1,0),Aperture(5,"C",1))])
 gap,reason=Components(build_copper(l)).slot_ring(slot())
 assert gap is None and reason

def test_review_split_keeps_all_objects_and_source():
 ap=Aperture(2,"C",1)
 l=Layer("drl","钻孔",flashes=[Flash(Point(10,10),ap)],draws=[slot()],
         drill_span=(1,4),drill_depth="through",file_function=("mixedplating","1","4"),
         native_drill_dialect="kicad_mixed",native_drill_plating={2:True},native_drill_function={2:"component"})
 d=review_drill_geometry(Board(layers=[l]))
 assert len(d)==2 and sum(x.object_count for x in d)==l.object_count
 assert circles(d[0]) and verified_native_slots(d[1],4)
 assert all(native_mixed_through(x,1,4) for x in d)
 assert len(l.flashes)==len(l.draws)==1 and l.drill_plated is None

def test_review_split_never_drops_unknown_or_clear():
 a=Aperture(2,"C",1)
 l=Layer("drl","钻孔",flashes=[Flash(Point(10,10),a,polarity="C")],draws=[slot()])
 d=review_drill_geometry(Board(layers=[l]))
 assert len(d)==1 and d[0].object_count==2
 assert not circles(d[0])
