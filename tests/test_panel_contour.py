"""Real contour routing, material topology and explicit review-only export."""
from dataclasses import replace
import json

import pytest
import shapely as sh

from clearcam.model import Aperture, Draw, Flash, Layer, Point
from clearcam.panelplan import PanelParams, plan_panel
from clearcam.panelize import build_panel, export_panel
from clearcam.panel_mechanical import export_mechanical_reference
from clearcam.project import load_directory
from test_panel_manual_bridges import irregular
from test_panel_mouse_bite_geometry import PEN

PARAMS = PanelParams(contour_route=True, mouse_bite_count=4)


def notch(rounded=True, slot=False):
    # 6 mm wide re-entrant semicircle. Material below the arc is kept.
    b = irregular()
    pts = [Point(*q) for q in [(0,0),(36,0),(36,30),(12,30),(12,25),(6,25),(6,30),(0,30)]]
    b.layers[0].draws = [Draw(a,z,PEN,True,True,Point(9,25)) if i==4 and rounded
                         else Draw(a,z,PEN) for i,(a,z) in enumerate(zip(pts,pts[1:]+pts[:1]))]
    if slot:
        b.layers[0].draws.extend([
            Draw(Point(22,13),Point(18,13),PEN,True,False,Point(20,13)),
            Draw(Point(18,13),Point(22,13),PEN,True,False,Point(20,13))])
    return b


def test_indented_board_and_inner_slot_roundtrip(tmp_path):
    result = build_panel(notch(slot=True), PARAMS)
    p = result.plan
    assert not p.export_block_reason, p.export_block_reason
    assert p.route_proof and len(p.tabs)==8 and len(p.bites)==64
    assert p.route_proof.measures["rail_bridges"]==4
    assert p.route_proof.measures["exterior_clearing_passes"]>0
    assert p.route_proof.measures["bridges_proved"]==8
    assert not p.preview_bridge_holes
    paths = export_panel(result,tmp_path)
    assert {"panel_outline.gbr","panel_drill.drl","panel_route.gbr"} <= {x.name for x in paths}
    rt = {l.name:l for l in load_directory(tmp_path).layers}
    assert rt["panel_drill.drl"].drill_plated is False
    assert len(rt["panel_outline.gbr"].draws)>20
    routes = rt["panel_route.gbr"].draws
    assert len(routes)==len(p.cuts)
    lines = sh.MultiLineString([[(s.start.x,s.start.y),(s.end.x,s.end.y)] for s in routes])
    # Analytic witness against the original radii (3 mm notch, 2 mm inner slot).
    for dx,dy,_ in p.cells:
        assert lines.distance(sh.Point(dx+9,dy+22)) == pytest.approx(.8,abs=.003)
        assert lines.distance(sh.Point(dx+20,dy+11)) == pytest.approx(.8,abs=.003)
        assert lines.distance(sh.Point(dx+18,dy+5))>4
    assert all(a.aperture.size_x==1.6 for a in routes)
    # Include surrounding offcut. The two left recesses used to shed chips.
    stock = sh.box(6,-4,88,86)
    remainder = stock.difference(sh.line_merge(lines).buffer(.8,quad_segs=48))
    assert len(remainder.geoms)==2
    assert p.route_proof.measures["removed_from_target_mm2"] == pytest.approx(0, abs=1e-6)


@pytest.mark.parametrize("failure", ["sharp","oversize","partial","stack","unknown_macro",
                                      "drill","slot","cu","shifted","negative","depth","repair"])
def test_uncertain_or_unsafe_stops_both_writers(tmp_path,failure):
    b = notch(rounded=failure!="sharp")
    s = PARAMS
    if failure=="oversize":
        s = replace(s,router_bit_diameter=2.1)
    elif failure=="partial":
        b.layers[0].draws.pop()
    elif failure=="stack":
        b.layers[1].copper_level=1
        b.layers[2].copper_level=4
    elif failure=="unknown_macro":
        b.layers[1].flashes.append(Flash(Point(5,7),Aperture(15,"MACRO",.01,macro_name="RoundRect")))
    elif failure=="drill":
        b.layers.append(Layer("fixture.drl","钻孔",flashes=[
            Flash(Point(36,15-1.275),Aperture(10,"C",.5))]))
    elif failure=="slot":
        b.layers.append(Layer("slot.drl","钻孔",draws=[
            Draw(Point(4,1),Point(7,.2),Aperture(10,"C",.3))]))
    elif failure=="cu":
        b.layers[1].visible=False
        b.layers[1].flashes.append(Flash(Point(9,21.7),Aperture(10,"C",.4)))
    elif failure=="shifted":
        b.layers[2].flashes.append(Flash(Point(9,26),PEN))
    elif failure=="negative":
        b.layers[2].negative=True
    elif failure=="depth":
        b.layers.append(Layer("blind.drl","钻孔",drill_depth="blind"))
    elif failure=="repair":
        b.preview_only_reason="锣槽原始坐标有异常"
    r = build_panel(b,s)
    assert r.plan.export_block_reason
    assert not r.plan.route_proof and not r.plan.cuts and not r.plan.bites
    assert not any(l.name in {"panel_outline","panel_route","panel_drill"} for l in r.board.layers)
    with pytest.raises(ValueError):
        export_panel(r,tmp_path)
    with pytest.raises(ValueError):
        export_mechanical_reference(b,s,tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mode", ["none","turn_x","turn_y","flip_x","flip_y"])
def test_rail_placements_and_measured_web(mode):
    p = replace(PARAMS, alternate=mode,rail_left=True,rail_right=True,
                manual_bridge_centers=(("X",0,0,(7.,)),("Y",2,1,(8.,))))
    q = plan_panel(irregular(),p)
    assert q.route_proof, q.export_block_reason
    lanes = {s.key:s.centers for s in q.bridge_lanes}
    assert lanes["X",0,0]==(7.,) and lanes["Y",2,1]==(8.,)
    assert lanes["X",1,0]==(10.,)
    assert len(q.rails)==4 and len(q.tabs)==12 and len(q.bites)==96
    assert q.route_proof.measures["bridges_proved"]==12
    assert q.route_proof.measures["npth_to_cutter_min_mm"]>=.1


def test_mechanical_references_do_not_unlock_full_export(tmp_path):
    from clearcam.project import MACRO_REVIEW_ONLY
    b = irregular()
    b.preview_only_reason=MACRO_REVIEW_ONLY
    b.layers[1].flashes.append(Flash(Point(5,7),
          Aperture(15,"MACRO",.01,macro_name="bound",keepout_radius=.4)))
    result = build_panel(b, PARAMS)
    assert result.plan.route_proof
    with pytest.raises(ValueError,match="自定义光圈"):
        export_panel(result,tmp_path)
    dest = export_mechanical_reference(b,PARAMS,tmp_path)
    review = json.loads((dest/"REVIEW_ONLY.json").read_text(encoding="utf-8"))
    assert review["production_release"] is False
    assert review["checks"]["bounded_macros_per_unit"]==1
    assert {x["name"] for x in review["files"]}=={
        "REFERENCE_ONLY_panel_"+x for x in ("rails.gbr","route.gbr","outline.gbr","drill.drl")}
    with pytest.raises(FileExistsError):
        export_mechanical_reference(b,PARAMS,tmp_path)


def test_cached_edges_recheck_same_count_changes():
    from clearcam.panelplan import measure_profile
    board = irregular()
    profile = measure_profile(board)
    cache = {}
    assert plan_panel(board,PARAMS,profile,preview_cache=cache).route_proof
    # Change a frozen primitive inside the same mutable list, with no count change.
    board.layers[1].flashes[0] = Flash(Point(19.925,7),PEN)
    trial = plan_panel(board,PARAMS,profile,preview_cache=cache)
    assert "铜" in trial.export_block_reason and not trial.cuts


def test_evenly_spaced_holes_require_real_web_and_router_room():
    board = irregular()
    bad = replace(PARAMS,mouse_bite_spacing=.56)
    assert not plan_panel(board,bad).route_proof
    # A gap equal to the bit leaves no room for the two guards.
    assert not plan_panel(board,replace(PARAMS,gap_x=1.6)).route_proof
    plan = plan_panel(board,replace(PARAMS,mouse_bite_count=5,groups=2,gap_x=3.4))
    assert plan.route_proof,plan.export_block_reason
    assert len(plan.bites)==160
    assert plan.route_proof.measures["components_after_tab_break"]==6


def test_no_hidden_small_hole_inside_tab_allowance():
    board = irregular()
    a,z,c = Point(19.4,10),Point(19.8,10),Point(19.6,10)
    board.layers[0].draws.extend((Draw(a,z,PEN,True,False,c),Draw(z,a,PEN,True,False,c)))
    q = plan_panel(board,PARAMS)
    assert not q.route_proof and q.export_block_reason


def test_legacy_commented_stack_and_nonplated_span():
    from clearcam.file_function import apply_file_function
    layer = Layer("test.gbr","其他")
    apply_file_function(layer,"G04 #@! TF.FileFunction,Copper,L8,Bot*")
    assert layer.kind=="底层线路" and layer.copper_level==8
    drill = Layer("test.drl","钻孔")
    apply_file_function(drill,"; #@! TF.FileFunction,NonPlated,1,8,NPTH")
    assert drill.drill_plated is False and drill.drill_span==(1,8)
    bad = Layer("bad.gbr","其他")
    apply_file_function(bad,"G04 #@! TF.FileFunction,Copper,L8,Bot*\n%TF.FileFunction,Copper,L4,Bot*%")
    assert bad.warnings


def test_macro_bound_does_not_follow_name():
    from clearcam.gerber import GerberParser
    source = ("%FSLAX46Y46*%%MOMM*%%AMRoundRect*4,1,3,0,0,1,0,0,1,0,0,$1*%"
              "%ADD10RoundRect,90*%D10*X0Y0D03*M02*")
    original = GerberParser().parse(source).flashes[0].aperture
    assert original.keepout_radius==1
    changed = GerberParser().parse(source.replace("$1*%","$1*1,1,5,8,0*%")).flashes[0].aperture
    assert changed.keepout_radius is None


def test_roundtrip_corruption_does_not_publish_mechanics(tmp_path,monkeypatch):
    from clearcam import panel_mechanical as mech
    real = mech.write_excellon
    def shifted(layer,path,**kwargs):
        real(layer,path,**kwargs)
        path.write_text(path.read_text().replace("T02C0.550000","T02C0.650000"))
    monkeypatch.setattr(mech,"write_excellon",shifted)
    with pytest.raises(ValueError,match="回读"):
        export_mechanical_reference(irregular(),PARAMS,tmp_path)
    assert not list(tmp_path.iterdir())


def test_rail_drag_is_committed_only_when_safe():
    from PySide6.QtWidgets import QApplication
    from clearcam.main_window import MainWindow, PanelizeDialog
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.set_board(irregular())
    dlg = PanelizeDialog(win)
    try:
        dlg.mb_count.setValue(4)
        key = ("Y",0,0)
        dlg._edit_bridge(key,(7.,))
        good = dlg.schematic.plan
        assert good.route_proof and dlg._manual_bridges[key]==(7.,)
        dlg._edit_bridge(key,(.1,))
        assert dlg.schematic.plan is good and dlg._manual_bridges[key]==(7.,)
        assert dlg.mechanical_btn.isEnabled() and dlg.export_btn.isEnabled()
        dlg.rail_tb.setChecked(False)
        assert not dlg._manual_bridges and dlg.schematic.plan.route_proof
        assert dlg.schematic.plan.route_proof.measures["components_after_tab_break"]==4
    finally:
        dlg.reject()
        win.close()
        app.processEvents()
