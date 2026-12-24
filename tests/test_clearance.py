from math import pi, sqrt
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication
from clearcam.measure import MeasuredHole
from clearcam.clearance import clearance,hole_feature,pick_feature
from clearcam.main_window import MainWindow
from clearcam.render import LayerRenderer
from clearcam.model import Aperture,Board,Draw,Flash,Layer,Point

def test_slot_to_slot_shortest_is_not_the_centreline_gap():
    a=hole_feature(MeasuredHole(0,0,8,2,0,"slot"))
    b=hole_feature(MeasuredHole(2,4,8,2,0,"slot"))
    res=clearance(a,b)
    assert res["distance"]==2. and res["exact"]
    assert res["a"][0]==res["b"][0]
    assert res["a"][1]==1 and res["b"][1]==3

def test_overlap_of_circle_and_ellipse_is_zero():
    z=clearance(hole_feature(MeasuredHole(0,0,2,2)),
                hole_feature(MeasuredHole(0,0,8,5,pi/7,"ellipse")))
    assert z["distance"]==0. and z["contact"]

def layers():
    copper=Layer("f.gtl","顶层线路")
    copper.flashes=[Flash(Point(10,10),Aperture(1,"R",4,4))]
    outline=Layer("b.gko","板框",draws=[Draw(Point(4,0),Point(4,20),Aperture(2,"C",.30))])
    return copper,outline

def test_copper_to_source_border_and_slot_to_copper():
    copper,outline=layers()
    board=Board(layers=[copper,outline])
    r=LayerRenderer()
    c=pick_feature(board,r,(10,10),.2,None,[copper])
    edge=pick_feature(board,r,(4,12),.2,None,[copper])
    assert edge.kind=="edge"
    z=clearance(edge,c)
    assert z['distance']==pytest.approx(4,abs=.001)
    assert abs(z['a'][0]-4)<.001 and abs(z['b'][0]-8)<.001
    h=hole_feature(MeasuredHole(5,10,4,1,pi/2,"slot"))
    assert clearance(h,c)["distance"]==pytest.approx(2.5,abs=.005)
    # Generic GM1 is not assumed to be the finished board profile.
    outline.name="drawing.gm1"
    assert pick_feature(board,r,(4,12),.2,None,[copper]) is None

def test_cleared_area_is_not_measurable_as_copper():
    copper,_=layers()
    copper.flashes.append(Flash(Point(10,10),Aperture(2,"C",2),"C"))
    board=Board(layers=[copper])
    assert pick_feature(board,LayerRenderer(),(10,10),.2,None,[copper]) is None

def test_menu_wires_shortest_distance_to_two_actual_canvas_clicks():
    app=QApplication.instance() or QApplication([])
    copper,edge=layers()
    w=MainWindow()
    w.set_board(Board(layers=[copper,edge]))
    w.show(); app.processEvents()
    w.clearance_action.trigger()
    assert w.canvas.measure_kind=="clearance"
    w.canvas._measure_click(w.canvas.to_screen(4,12))
    w.canvas._measure_click(w.canvas.to_screen(10,10))
    assert w.canvas._measure_result['distance']==pytest.approx(4,abs=.001)
    w.canvas.grab()
    w.annular_action.trigger()
    assert w.canvas.measure_kind=="annular" and not w.canvas._measure_sel
    w.close()



def test_annular_menu_uses_pth_scope_and_nearest_edge():
    app=QApplication.instance() or QApplication([])
    top=Layer("top.gtl","顶层线路",copper_level=1,
              file_function=("copper","l1","top"),
              flashes=[Flash(Point(0.1,0),Aperture(12,"C",1.6))])
    bottom=Layer("bottom.gbl","底层线路",copper_level=2,file_function=("copper","l2","bot"))
    drill=Layer("x2.drl","钻孔",drill_plated=True,drill_depth="through",drill_span=(1,2),
              file_function=("plated","1","2","pth"),
              flashes=[Flash(Point(0,0),Aperture(1,"C",.8))])
    w=MainWindow();w.set_board(Board(layers=[top,bottom,drill]));w.show();app.processEvents()
    w.annular_action.trigger()
    w.canvas.set_measure_copper(top)
    w.canvas._measure_click(w.canvas.to_screen(0,0))
    assert w.canvas._measure_result and "0.300 mm" in w.canvas._measure_result["text"]
    a,b=w.canvas._measure_result["a"],w.canvas._measure_result["b"]
    assert a==pytest.approx((-.4,0),abs=.003)
    assert b==pytest.approx((-.7,0),abs=.003)
    w.canvas.grab()
    drill.drill_plated=False
    w.canvas._measure_click(w.canvas.to_screen(0,0))
    assert w.canvas._measure_result is None and w.canvas._measure_notice
    w.close()

