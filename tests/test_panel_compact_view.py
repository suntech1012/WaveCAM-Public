from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from clearcam.main_window import MainWindow,PanelizeDialog
from test_panel_edge_bridge import rounded

def test_rotation_is_view_only_and_feature_drag_uses_original_mm(tmp_path,monkeypatch):
    import clearcam.main_window as ui
    app=QApplication.instance() or QApplication([])
    settings=QSettings(str(tmp_path/'compact.ini'),QSettings.Format.IniFormat)
    monkeypatch.setattr(ui,"_settings",lambda:settings)
    w=MainWindow();w.set_board(rounded())
    d=PanelizeDialog(w);d.resize(1400,850);d.show();app.processEvents()
    c=d.schematic; plan=c.plan; params=d._params(); assert plan
    # Explicit 90° view is clockwise and preserves every coordinate and all data.
    d.view_orientation.setCurrentIndex(1);app.processEvents()
    original_scale=c._scale
    a=plan.tooling[0]; b=plan.tooling[1]
    assert c.to_screen(a.x+1,a.y).x()>c.to_screen(a.x,a.y).x()
    d.view_orientation.setCurrentIndex(2);app.processEvents()
    assert c._rotated and c.plan is plan and d._params()==params
    assert c.to_screen(a.x+1,a.y).y()>c.to_screen(a.x,a.y).y()
    for pt in (*plan.tooling,*plan.fiducials):
        x,y=c.to_board(c.to_screen(pt.x,pt.y))
        assert abs(x-pt.x)<1e-9 and abs(y-pt.y)<1e-9
    QTest.mouseClick(d.feature_btn,Qt.MouseButton.LeftButton)
    assert d.feature_btn.isChecked()
    start=c.to_screen(a.x,a.y).toPoint(); end=c.to_screen(a.x,a.y-1.6).toPoint()
    QTest.mousePress(c,Qt.MouseButton.LeftButton,pos=start)
    QTest.mouseMove(c,end)
    QTest.mouseRelease(c,Qt.MouseButton.LeftButton,pos=end)
    app.processEvents()
    assert d._feature_moves and abs(c.plan.tooling[0].y-(a.y-1.6))<.2
    plan2=c.plan;params2=d._params()
    d.view_orientation.setCurrentIndex(0);app.processEvents()
    assert c.plan is plan2 and d._params()==params2
    d.reject();w.close()
