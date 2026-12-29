from dataclasses import replace
from unittest.mock import patch
import pytest
from PySide6.QtCore import Qt,QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from clearcam.model import Point,Layer,Flash,Aperture
from clearcam.panelplan import PanelParams,plan_panel
from clearcam.panelize import build_panel,export_panel
from clearcam.project import load_directory
from test_panel_mouse_bite_geometry import board
from test_panel_edge_bridge import rounded

@pytest.mark.parametrize("contour",[False,True])
def test_move_verify_export(tmp_path,contour):
    source=rounded() if contour else board()
    p=PanelParams(contour_route=contour,mouse_bite_count=4)
    original=plan_panel(source,p)
    assert not original.export_block_reason
    hole,mark=original.tooling[0],original.fiducials[0]
    moves=(("tooling",0,hole.x,hole.y-1),("mark",0,mark.x+1,mark.y))
    result=build_panel(source,replace(p,feature_moves=moves))
    q=result.plan
    assert not q.export_block_reason
    assert q.tooling[0]==Point(hole.x,hole.y-1) and q.fiducials[0]==Point(mark.x+1,mark.y)
    assert q.bites==original.bites and q.cuts==original.cuts
    assert q.tooling[1:]==original.tooling[1:] and q.fiducials[1:]==original.fiducials[1:]
    export_panel(result,tmp_path)
    out=load_directory(tmp_path)
    drill=next(x for x in out.layers if x.name=="panel_drill.drl")
    assert any(f.center==q.tooling[0] and f.aperture.size_x==p.tooling_hole_diameter for f in drill.flashes)
    top=next(x for x in out.layers if x.kind=="顶层线路")
    mask=next(x for x in out.layers if x.kind=="顶层阻焊")
    assert any(f.center==q.fiducials[0] and f.aperture.size_x==p.fiducial_diameter for f in top.flashes)
    assert any(f.center==q.fiducials[0] and f.aperture.size_x==p.fiducial_diameter+p.fiducial_mask_opening for f in mask.flashes)
    assert "手动Mark" in (tmp_path/"CAM_REVIEW.md").read_text(encoding="utf-8-sig")

@pytest.mark.parametrize("mode",["board","another_rail","another_feature","edge","invalid_id","duplicate","nonfinite","score"])
def test_invalid_manual_feature_fails(mode):
    source=board()
    p=PanelParams(mouse_bite_count=4)
    q=plan_panel(source,p); h=q.tooling[0]; m=q.fiducials[0]
    if mode=="board": moves=(("tooling",0,20.,20.),)
    elif mode=="another_rail": moves=(("tooling",0,q.tooling[-1].x,q.tooling[-1].y-1),)
    elif mode=="another_feature": moves=(("tooling",0,m.x,m.y),)
    elif mode=="edge": moves=(("tooling",0,h.x,2.1),)
    elif mode=="invalid_id": moves=(("tooling",999,h.x,h.y),)
    elif mode=="duplicate": moves=(("tooling",0,h.x,h.y),("tooling",0,h.x,h.y-1))
    elif mode=="nonfinite": moves=(("tooling",0,float("nan"),h.y),)
    else:
        p=replace(p,separation="vcut")
        moves=(("tooling",0,30.,h.y),)
    with pytest.raises(ValueError): plan_panel(source,replace(p,feature_moves=moves))

def test_mask_clearance_from_offboard_opening():
    source=board()
    p=PanelParams(mouse_bite_count=4)
    source.layers.append(Layer("mask.gts","顶层阻焊",flashes=[Flash(Point(8,-4),Aperture(101,"C",2.0))]))
    with pytest.raises(ValueError,match="阻焊"):
        plan_panel(source,replace(p,feature_moves=(("mark",0,18.,6.),)))

def test_qt_feature_move_invalid_reset_and_recipe(tmp_path,monkeypatch):
    import clearcam.main_window as ui
    app=QApplication.instance() or QApplication([])
    ini=QSettings(str(tmp_path/"recipes.ini"),QSettings.Format.IniFormat)
    monkeypatch.setattr(ui,"_settings",lambda:ini)
    w=ui.MainWindow();w.set_board(rounded())
    d=ui.PanelizeDialog(w);d.resize(1400,850);d.show();app.processEvents()
    assert not d.rail_width.isVisible() and d.export_btn.isEnabled()
    QTest.mouseClick(d.feature_btn,Qt.MouseButton.LeftButton)
    c=d.schematic; q=c.plan
    mover=q.tooling[0]
    def drag(a,b):
        QTest.mousePress(c,Qt.MouseButton.LeftButton,pos=c.to_screen(*a).toPoint())
        QTest.mouseMove(c,c.to_screen(*b).toPoint())
        QTest.mouseRelease(c,Qt.MouseButton.LeftButton,pos=c.to_screen(*b).toPoint())
        app.processEvents()
    drag((mover.x,mover.y),(mover.x,mover.y-1.6))
    assert d._feature_moves and c.plan.tooling[0]!=mover
    prior=c.plan
    pos=prior.tooling[0]
    drag((pos.x,pos.y),(20,20))
    assert c.plan is prior and "保持不变" in d.status.text()
    with patch("PySide6.QtWidgets.QInputDialog.getText",return_value=("本机方案",True)): d.recipes.save()
    assert "本机方案" in d.recipes.items
    QTest.mouseClick(d.reset_bridges_btn,Qt.MouseButton.LeftButton)
    assert not d._feature_moves and c.plan.tooling[0]==mover
    d.reject();w.close()
