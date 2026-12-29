"""Facing edges, material after drilling, and regression tests for rejected picks."""
from collections import Counter
from dataclasses import replace
from math import dist, hypot

import pytest
import shapely as g

from clearcam.model import Aperture, Draw, Flash, Layer, Point
from clearcam.panelize import build_panel, export_panel
from clearcam.panelplan import PanelParams, plan_panel
from clearcam.project import load_directory
from test_panel_mouse_bite_geometry import PEN, board


def rounded(r=4):
    unit = board()
    hi = 20-r
    ends = [(r,0),(hi,0),(20,r),(20,hi),(hi,20),(r,20),(0,hi),(0,r)]
    centres = iter([(hi,r),(hi,hi),(r,hi),(r,r)])
    unit.layers[0].draws = [
        Draw(Point(*x),Point(*y),PEN,True,False,Point(*next(centres)))
        if i%2 else Draw(Point(*x),Point(*y),PEN)
        for i,(x,y) in enumerate(zip(ends,ends[1:]+ends[:1]))]
    return unit


def polygon(points):
    unit = board()
    unit.layers[0].draws = [Draw(Point(*a),Point(*b),PEN)
                            for a,b in zip(points,points[1:]+points[:1])]
    return unit


def slope():
    return polygon([(0,0),(24,0),(26,20),(2,20)])


def params(at=3.25, axis="X", seam=1, segment=0, **kwargs):
    p = PanelParams(contour_route=True,mouse_bite_count=4,mouse_bite_diameter=.35,
                    mouse_bite_spacing=.55,edge_picks=((axis,seam,segment,at),))
    return replace(p,**kwargs)


def approved(unit,p):
    q = plan_panel(unit,p)
    assert q.route_proof and not q.export_block_reason, q.export_block_reason
    proof = q.route_proof
    assert len(proof.edge_bridges)==len(p.edge_picks)
    assert proof.measures["bridges_proved"]==len(q.tabs)
    assert proof.measures["connected_components"]==1
    assert proof.measures["npth_to_cutter_min_mm"]>=.099998
    assert len(q.bites)==len(q.tabs)*p.mouse_bite_count*2
    return q


def denied(unit,p):
    try:
        q = plan_panel(unit,p)
    except ValueError as exc:
        return str(exc)
    assert q.export_block_reason and not q.route_proof
    assert not q.cuts and not q.bites and not q.tabs
    return q.export_block_reason


def xy(pt):
    return pt.x,pt.y


@pytest.mark.parametrize("axis",["X","Y"])
@pytest.mark.parametrize("alternate",["none","turn_x","turn_y","flip_x","flip_y"])
def test_exact_arc_contacts_offset_rows_and_pitch(axis,alternate):
    q = approved(rounded(),params(axis=axis,alternate=alternate))
    edge, = q.route_proof.edge_bridges
    assert edge.kinds==("arc","arc")
    assert q.route_proof.measures["components_after_tab_break"]==6
    assert not any(lane.key==edge.key for lane in q.bridge_lanes)
    def ns(q):
        return xy(q) if axis=="X" else (q.y,q.x)
    for i,c in enumerate((26,36)):
        n,s = ns(edge.contacts[i])
        assert s==13.25
        assert hypot(n-c,s-14)==pytest.approx(4,abs=1e-10)
        row = [ns(h) for h in edge.holes[i*4:i*4+4]]
        for u,v in row:
            assert hypot(u-c,min(v-14,0))==pytest.approx(4.18,abs=1e-6)
        assert min(v for _,v in row)<14<max(v for _,v in row)
        for a,b in zip(row,row[1:]):
            assert dist(a,b)==pytest.approx(.55,abs=1.5e-6)


def test_small_radius_has_two_holes_per_face_only_for_short_row():
    p = params(.93,mouse_bite_count=2,mouse_bite_diameter=.30,mouse_bite_spacing=.45)
    assert len(approved(rounded(1),p).route_proof.edge_bridges[0].holes)==4
    assert denied(rounded(1),replace(p,mouse_bite_count=4))
    assert denied(rounded(.8),params(.7,mouse_bite_count=2,mouse_bite_diameter=.30,
                                     mouse_bite_spacing=.45))


def test_oblique_bridge_replaces_missing_lane_and_exports(tmp_path):
    p = params(10,rows=1)
    assert "共同直边" in denied(slope(),replace(p,edge_picks=()))
    q = approved(slope(),p)
    tab, = q.route_proof.edge_bridges
    assert [xy(q) for q in tab.contacts]==[(35,20),(39,20)]
    assert tab.kinds==("slope","slope") and tab.normal_error==0
    assert abs(tab.shape.area-4.04*2.2)<1e-7
    for i,base in enumerate([34,38]):
        for pt in tab.holes[i*4:i*4+4]:
            assert (pt.x-base-.1*(pt.y-10))/hypot(1,.1)==pytest.approx((1-2*i)*.18,abs=1e-6)
    export_panel(build_panel(slope(),p),tmp_path)
    layers = load_directory(tmp_path).layers
    npth, = [layer for layer in layers if layer.name=="panel_drill.drl"]
    assert npth.drill_plated is False
    assert Counter(xy(h.center) for h in npth.flashes if h.aperture.size_x==.35)==Counter(
        xy(q) for q in q.bites)
    route, = [layer for layer in layers if layer.name=="panel_route.gbr"]
    strokes = [g.LineString([xy(d.start),xy(d.end)]) for d in route.draws]
    cut = g.union_all([s.buffer(.8,quad_segs=48) for s in strokes])
    blank = g.box(5,-5,70,45).difference(cut)
    retained, = [b for b in g.get_parts(blank) if b.contains(g.Point(20,20))]
    holes = g.union_all([g.Point(xy(h.center)).buffer(h.aperture.size_x/2) for h in npth.flashes])
    material = retained.difference(holes)
    assert material.geom_type=="Polygon" and material.covers(g.box(34.95,19.96,39.05,20.04))
    assert not material.intersects(g.Point(37,17))


@pytest.mark.parametrize("axis,seam,rail", [("X",0,"rail_left"),("X",2,"rail_right"),
                                             ("Y",0,"rail_bottom"),("Y",2,"rail_top")])
def test_arc_to_actual_process_rail(axis,seam,rail):
    q = approved(rounded(),params(axis=axis,seam=seam,**{rail:True}))
    tab, = q.route_proof.edge_bridges
    assert sorted(tab.kinds)==["arc","line"]
    assert q.route_proof.measures["rail_bridges"]==2*len(q.rails)
    assert tab.key==(axis,seam,0)


def test_two_distinct_replacements_and_manual_straight_bridge_coexist():
    q = approved(rounded(),params(edge_picks=(("X",1,0,3.25),("Y",1,1,16.75)),
                                  manual_bridge_centers=(("Y",1,0,(10.,)),)))
    assert len(q.tabs)==8 and len(q.bridge_lanes)==6
    assert q.route_proof.measures["components_after_tab_break"]==6


@pytest.mark.parametrize("at", [.4,2.6,10.,19.9,float("inf"),float("nan")])
def test_out_of_support_normal_mismatch_or_axis_aligned_only(at):
    message = denied(rounded(),params(at))
    if at==2.6:
        assert "法向" in message


@pytest.mark.parametrize("options",[
    dict(groups=2),dict(mouse_bite_count=3),dict(mouse_bite_count=14),
    dict(mouse_bite=False),dict(contour_route=False),dict(separation="none"),
    dict(gap_x=1.6),dict(gap_x=6.1),dict(mouse_bite_spacing=.42),
    dict(manual_bridge_centers=(("X",1,0,(10.,)),)),
    dict(edge_picks=(("X",1,0,3.25),("X",1,0,3.4))),
    dict(edge_picks=(("X",0,0,3.25),)),dict(edge_picks=(("Z",1,0,3.25),)),
    dict(edge_picks=(("Y",1,-1,3.25),)),dict(edge_picks=(("Y",1,2,3.25),))])
def test_bad_intent_never_falls_back_to_auto(options):
    assert denied(rounded(),params(**options))


def test_no_implicit_join_over_kink_and_no_inaccessible_concave_notch():
    kink = polygon([(0,0),(20,0),(21,10),(21,20),(1,20)])
    assert "相切" in denied(kink,params(10,rows=1))
    notch = polygon([(0,0),(24,0),(26,20),(15,20),(15,13),(14,13),(14,20),(2,20)])
    assert "凹角" in denied(notch,params(10,rows=1))


@pytest.mark.parametrize("kind",["hit","slot","copper","missing","open","offset"])
def test_bad_source_blocks_even_at_geometrically_valid_pick(kind):
    b = rounded()
    pt = Point(19.93,3.25)
    tool = Aperture(12,"C",.48)
    if kind=="copper":
        b.layers[1].flashes.append(Flash(pt,tool))
    elif kind=="missing":
        b.layers[1].copper_level,b.layers[2].copper_level = 1,4
    elif kind=="open":
        b.layers[0].draws.pop()
    elif kind=="offset":
        b.layers[1].flashes.append(Flash(Point(120,30),tool))
    else:
        layer = Layer("original.drl","钻孔",drill_plated=True)
        if kind=="hit":
            layer.flashes.append(Flash(pt,tool))
        else:
            layer.draws.append(Draw(pt,Point(19,2),tool))
        b.layers.append(layer)
    assert denied(b,params())

def test_circular_unit_needs_all_four_real_seams_and_no_straight_surrogate(tmp_path):
    b = board()
    pts = [Point(10,0),Point(20,10),Point(10,20),Point(0,10)]
    b.layers[0].draws = [Draw(a,z,PEN,True,False,Point(10,10))
                         for a,z in zip(pts,pts[1:]+pts[:1])]
    keys = (("X",1,0,9.2),("X",1,1,10.75),("Y",1,0,9.1),("Y",1,1,10.4))
    p = params(rail_bottom=False,rail_top=False,edge_picks=keys)
    for i in range(1,len(keys)):
        partial = replace(p,edge_picks=keys[:i])
        q = plan_panel(b,partial)
        assert len(q.pending_edge_bridges)==i
        assert not q.route_proof and not q.bites and not q.tabs and not q.cuts
        assert "待选" in q.export_block_reason
        with pytest.raises(ValueError):
            export_panel(build_panel(b,partial),tmp_path)
        assert not list(tmp_path.iterdir())
    q = approved(b,p)
    assert len(q.tabs)==4 and not q.bridge_lanes and not q.pending_edge_bridges
    assert q.route_proof.measures["components_after_tab_break"]==4
    for t in q.visible_edge_bridges:
        assert t.kinds==("arc","arc")
        for contact in t.contacts:
            assert min(dist(xy(contact),(x,y)) for x in (20,42) for y in (20,42))==pytest.approx(10)


def test_shoulder_angle_rejection_and_projection_width_limits():
    assert "倾角" in denied(rounded(),params(2.10))
    assert "24 mm" in denied(rounded(),params(mouse_bite_spacing=9))
    assert "跨距" in denied(rounded(),params(gap_x=5.92))


def test_invalid_and_duplicate_keys():
    assert denied(rounded(),params(edge_picks=(("X",1,True,3.25),)))
    assert denied(rounded(),params(edge_picks=(("X",1,0,False),)))
    assert denied(rounded(),params(edge_picks=(("X",1,0),)))
    assert denied(rounded(),params(edge_picks=(("X",1,0,2.98),("X",1,0,3.25))))
    assert denied(board(),params())


def test_rejected_edit_cannot_be_exported_as_a_default(tmp_path):
    from clearcam.panel_mechanical import export_mechanical_reference
    p = params(2.6)
    result = build_panel(rounded(),p)
    assert not result.plan.route_proof
    with pytest.raises(ValueError):
        export_panel(result,tmp_path)
    with pytest.raises(ValueError):
        export_mechanical_reference(rounded(),p,tmp_path)
    assert not list(tmp_path.iterdir())


def test_actual_qt_missing_seams_drag_rejection_undo_and_reset():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from clearcam.main_window import MainWindow,PanelizeDialog

    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.set_board(slope())
    dlg = PanelizeDialog(w)
    dlg.resize(1380,850)
    dlg.show()
    app.processEvents()
    dlg.mb_count.setValue(4)
    dlg.mb_dia.setValue(.35)
    dlg.mb_space.setValue(.55)
    canvas = dlg.schematic
    left = Qt.MouseButton.LeftButton
    def click(button):
        QTest.mouseClick(button,left)
        app.processEvents()
    def edit(a,b=None,x=37):
        start = canvas.to_screen(37,a).toPoint()
        if b is None:
            QTest.mouseClick(canvas,left,pos=start)
        else:
            end = canvas.to_screen(x,b).toPoint()
            QTest.mousePress(canvas,left,pos=start)
            QTest.mouseMove(canvas,end)
            QTest.mouseRelease(canvas,left,pos=end)
        app.processEvents()
    try:
        assert not dlg.export_btn.isEnabled()
        click(dlg.edge_btn)
        edit(20)
        assert len(canvas.plan.pending_edge_bridges)==1
        assert not dlg.export_btn.isEnabled() and not dlg.mechanical_btn.isEnabled()
        edit(42)
        assert len(canvas.plan.route_proof.edge_bridges)==2
        assert dlg.export_btn.isEnabled()
        original = canvas.plan
        edit(42,43.5)
        assert original.cuts!=canvas.plan.cuts
        assert original.bites!=canvas.plan.bites
        assert original.visible_edge_bridges[0]==canvas.plan.visible_edge_bridges[0]
        moved = canvas.plan
        edit(43.5,42,33.5)
        assert canvas.plan is moved
        assert "现有方案保持不变" in dlg.status.text()
        click(dlg.undo_edge_btn)
        assert original.cuts==canvas.plan.cuts and original.bites==canvas.plan.bites
        click(dlg.undo_edge_btn)
        assert not dlg.export_btn.isEnabled() and len(canvas.plan.pending_edge_bridges)==1
        click(dlg.reset_bridges_btn)
        assert not canvas.plan.pending_edge_bridges and not dlg.undo_edge_btn.isEnabled()
        assert not dlg.export_btn.isEnabled()
    finally:
        dlg.reject()
        w.close()


def test_mechanical_reference_roundtrip_records_true_contacts(tmp_path):
    import json
    from clearcam.panel_mechanical import export_mechanical_reference
    path = export_mechanical_reference(rounded(),params(),tmp_path)
    meta = json.loads((path/"REVIEW_ONLY.json").read_text())
    assert meta["production_release"] is False and meta["reference_only"] is True
    bridge, = meta["checks"]["edge_bridges"]
    assert bridge["kinds"]==["arc","arc"] and len(bridge["holes_mm"])==8
    assert meta["params"]["edge_picks"]==[["X",1,0,3.25]]
    assert len(meta["files"])==4

def test_internal_arc_does_not_authorize_a_contact_on_a_straight_exterior():
    b = rounded()
    ring = [Point(16,8),Point(18,10),Point(16,12),Point(14,10)]
    b.layers[0].draws.extend(Draw(a,z,PEN,True,False,Point(16,10))
                             for a,z in zip(ring,ring[1:]+ring[:1]))
    assert len(approved(b,params()).profile.contours)==2
    assert "普通直边" in denied(b,params(10))


def test_shoulder_mismatch_is_rejected_even_with_matching_central_normals():
    message = denied(rounded(1),params(.925,mouse_bite_count=2))
    assert "桥肩法向" in message


def test_original_arc_cannot_be_a_repeated_or_inconsistent_support():
    b = rounded()
    b.layers[0].draws.append(b.layers[0].draws[1])
    assert denied(b,params())
    b = rounded()
    arc = b.layers[0].draws[1]
    b.layers[0].draws[1] = replace(arc,center=Point(arc.center.x+.0005,arc.center.y))
    assert denied(b,params())
