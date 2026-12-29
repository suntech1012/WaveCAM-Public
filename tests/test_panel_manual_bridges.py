from dataclasses import replace
from collections import Counter
import pytest
from clearcam.model import Aperture, Board, Draw, Layer, Flash, Point
from clearcam.panelize import PanelParams, build_panel, export_panel
from clearcam.panelplan import plan_panel
from clearcam.project import load_directory
from test_panel_mouse_bite_geometry import board, PEN

def test_internal_bridge_position_is_independent_and_exports(tmp_path):
    p=PanelParams(cols=2,rows=2,mouse_bite_count=4,manual_bridge_centers=(("X",1,0,(6.,14.)),))
    result=build_panel(board(),p)
    assert not result.plan.export_block_reason
    lanes={x.key:x for x in result.plan.bridge_lanes}
    assert lanes["X",1,0].centers==(6.,14.)
    assert lanes["X",1,1].centers==(10.,)
    assert lanes["Y",1,0].centers==(10.,)
    assert len(result.plan.bites)==40
    export_panel(result,tmp_path)
    out=next(x for x in load_directory(tmp_path).layers if x.name=="panel_drill.drl")
    actual=Counter((round(f.center.x,6),round(f.center.y,6)) for f in out.flashes if f.aperture.size_x==.55)
    assert actual==Counter((round(b.x,6),round(b.y,6)) for b in result.plan.bites)

@pytest.mark.parametrize("positions",[(.1,), (10.,11.), (float("nan"),), ()])
def test_invalid_manual_bridge_is_blocked(positions):
    p=PanelParams(cols=2,rows=1,mouse_bite_count=4,manual_bridge_centers=(("X",1,0,positions),))
    with pytest.raises(ValueError): plan_panel(board(),p)

def test_manual_move_into_existing_drill_blocks_export(tmp_path):
    source=Layer("source.drl","钻孔",drill_plated=True,flashes=[Flash(Point(20,5-1.275),Aperture(12,"C",.7))])
    b=board(source)
    p=PanelParams(cols=2,rows=1,mouse_bite_count=4)
    assert not plan_panel(b,p).export_block_reason
    result=build_panel(b,replace(p,manual_bridge_centers=(("X",1,0,(5.,)),)))
    assert "原始钻孔" in result.plan.export_block_reason
    with pytest.raises(ValueError): export_panel(result,tmp_path)

def irregular():
    q=[Point(2,0),Point(18,0),Point(20,2),Point(20,18),Point(18,20),Point(2,20),Point(0,18),Point(0,2)]
    b=board()
    b.layers[0]=Layer("edge.gko","板框",draws=[Draw(a,z,PEN) for a,z in zip(q,q[1:]+q[:1])])
    return b

def test_irregular_real_edges_candidates_are_never_cam_layers(tmp_path):
    p=PanelParams(cols=2,rows=2,mouse_bite_count=4)
    b=irregular()
    r=build_panel(b,p)
    assert not r.plan.profile.rectangular
    assert len(r.plan.bridge_lanes)==4
    assert len(r.plan.preview_bridge_holes)==32
    assert not r.plan.bites and not r.plan.cuts and not r.plan.tabs
    assert not any(x.name in {"panel_drill","panel_route"} for x in r.board.layers)
    assert r.plan.export_block_reason
    with pytest.raises(ValueError): export_panel(r,tmp_path)
    lane=r.plan.bridge_lanes[0]
    assert lane.windows[0][0]>2 and lane.windows[0][1]<18
    with pytest.raises(ValueError): plan_panel(b,replace(p,manual_bridge_centers=(("X",1,0,(1.,)),)))

def test_irregular_can_move_candidate_only():
    p=PanelParams(cols=2,rows=2,mouse_bite_count=4,manual_bridge_centers=(("Y",1,0,(7.,)),))
    plan=plan_panel(irregular(),p)
    assert plan.preview_bridge_holes and not plan.bites
    assert next(x for x in plan.bridge_lanes if x.key==("Y",1,0)).centers==(7.,)

def test_manual_canvas_real_events():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from clearcam.main_window import MainWindow,PanelizeDialog
    app=QApplication.instance() or QApplication([])
    win=MainWindow()
    win.set_board(board())
    dlg=PanelizeDialog(win); dlg.mb_count.setValue(4); dlg.resize(1160,740); dlg.show(); app.processEvents()
    dlg.edit_bridge_btn.setChecked(True)
    canvas=dlg.schematic
    lane=canvas.plan.bridge_lanes[0]
    a=canvas.to_screen(lane.start+lane.gap/2,lane.origin+lane.centers[0]).toPoint()
    b=canvas.to_screen(lane.start+lane.gap/2,lane.origin+6).toPoint()
    QTest.mousePress(canvas,Qt.MouseButton.LeftButton,pos=a)
    QTest.mouseMove(canvas,b)
    QTest.mouseRelease(canvas,Qt.MouseButton.LeftButton,pos=b)
    app.processEvents()
    lane=canvas.plan.bridge_lanes[0]
    assert lane.centers[0]==pytest.approx(6,abs=.2)
    assert canvas.plan.bridge_lanes[1].centers==(10.,)
    assert dlg.export_btn.isEnabled()
    # Add a bridge independently and delete it.
    c=canvas.to_screen(lane.start+lane.gap/2,lane.origin+14).toPoint()
    QTest.mouseDClick(canvas,Qt.MouseButton.LeftButton,pos=c); app.processEvents()
    assert len(canvas.plan.bridge_lanes[0].centers)==2
    QTest.mouseClick(canvas,Qt.MouseButton.RightButton,pos=c); app.processEvents()
    assert len(canvas.plan.bridge_lanes[0].centers)==1
    # Refuse removing the last bridge.
    QTest.mouseClick(canvas,Qt.MouseButton.RightButton,pos=b); app.processEvents()
    assert len(canvas.plan.bridge_lanes[0].centers)==1
    assert "至少保留" in dlg.status.text()
    dlg.reset_bridges_btn.click(); assert canvas.plan.bridge_lanes[0].centers==(10.,)
    dlg.reject();win.close()


def test_no_candidate_on_diamond_or_unverified_outline():
    b=board()
    q=[Point(10,0),Point(20,10),Point(10,20),Point(0,10)]
    b.layers[0]=Layer("edge.gko","板框",draws=[Draw(a,z,PEN) for a,z in zip(q,q[1:]+q[:1])])
    plan=plan_panel(b,PanelParams(mouse_bite_count=4))
    assert not plan.preview_bridge_holes and not plan.bridge_lanes and plan.export_block_reason

def test_stale_manual_reference_cannot_silently_move_to_different_lane():
    with pytest.raises(ValueError,match="手动连接桥"):
        plan_panel(board(),PanelParams(cols=2,rows=1,manual_bridge_centers=(("X",2,0,(10.,)),)))

def test_irregular_preview_with_source_collision_keeps_warning_and_no_cam():
    b=irregular()
    b.layers.append(Layer("source.drl","钻孔",drill_plated=True,
                  flashes=[Flash(Point(20,10-1.275),Aperture(12,"C",.7))]))
    plan=plan_panel(b,PanelParams(cols=2,rows=1,mouse_bite_count=4))
    assert plan.preview_bridge_holes and not plan.bites
    assert any("与原始钻孔/槽孔相碰" in w for w in plan.warnings)
    assert plan.export_block_reason

def test_dialog_rejects_colliding_manual_change_and_keeps_previous_plan():
    from PySide6.QtWidgets import QApplication
    from clearcam.main_window import MainWindow,PanelizeDialog
    app=QApplication.instance() or QApplication([])
    win=MainWindow()
    source=Layer("source.drl","钻孔",drill_plated=True,flashes=[Flash(Point(20,5-1.275),Aperture(12,"C",.7))])
    win.set_board(board(source)); dlg=PanelizeDialog(win)
    dlg.mb_count.setValue(4)
    old=dlg.schematic.plan
    dlg._edit_bridge(("X",1,0),(5.,))
    assert dlg.schematic.plan is old and not dlg._manual_bridges
    assert "现有方案保持不变" in dlg.status.text()
    assert dlg.export_btn.isEnabled()
    dlg.reject();win.close()
