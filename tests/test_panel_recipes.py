import json
from unittest.mock import patch
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
import clearcam.main_window as ui
from clearcam.panel_recipes import KEY
from test_panel_edge_bridge import rounded


def test_recipe_roundtrip(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    ini = QSettings(str(tmp_path/"test.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(ui,"_settings",lambda:ini)
    w = ui.MainWindow()
    w.set_board(rounded())
    d = ui.PanelizeDialog(w)
    d.show()
    app.processEvents()
    assert not d.rail_width.isVisible() and d.export_btn.isEnabled()
    d.advanced_toggle.click()
    assert d.rail_width.isVisible()
    d.rail_width.setValue(10)
    with patch("PySide6.QtWidgets.QInputDialog.getText",return_value=("甲厂",True)):
        d.recipes.save()
    d.recipes.pin()
    assert json.loads(ini.value(KEY))["default"]=="甲厂"
    d.reject()
    d = ui.PanelizeDialog(w)
    assert d.rail_width.value()==10
    d.recipes.select(0)
    assert d.rail_width.value()==8
    d.recipes.select(1)
    assert d.rail_width.value()==10
    old = d.schematic.plan
    raw = json.loads(ini.value(KEY))
    raw["items"]["甲厂"]["mb_count"]=True
    ini.setValue(KEY,json.dumps(raw))
    d.recipes.select(1)
    assert d.schematic.plan is old and d.rail_width.value()==10
    d.reject()
    d = ui.PanelizeDialog(w)
    assert d.rail_width.value()==8 and "损坏" in d.status.text()
    d.reject()
    w.close()
