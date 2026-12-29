import csv
import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication,QPushButton
from clearcam.dfm_company import Facts, load_catalog, review
from clearcam.dfm_company_ui import CompanyDialog, write_review
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point

def catalog():
    return {"schema":1,"source":"Fixture","thresholds":{"silk":.075,"dip_low":2.5,"dip_high":3.0,"thin_vcut":1.0,
             "hole_by_thickness":{"1.6":.3,"1.0":.2},"al_width_by_copper":{"1.0":.1524}},
            "rules":[dict(id=k,page=10,title=k,scope="fixture",evidence="fixture evidence",check=k)
                     for k in ("silk","dip_smt","via_min","al_width","thin_vcut")]}

def fg(b, facts=Facts()):
    return {i["id"]:r for i,r in review(b,catalog(),facts)}

def circle(x,y,d):
    return Flash(Point(x,y),Aperture(10,"C",d))

def rect(x,y,w,h):
    return Flash(Point(x,y),Aperture(11,"R",w,h))

def board():
    copper=Layer("copper","底层线路",flashes=[circle(i,0,1.2) for i in (0,2,4)]+[rect(2,2,.6,.4)])
    mask=Layer("mask","底层阻焊",flashes=[circle(i,0,1.4) for i in (0,2,4)]+[rect(2,2,.8,.6)])
    paste=Layer("paste","底层钢网",flashes=[rect(2,2,.5,.3)])
    drills=Layer("drill","钻孔",flashes=[circle(i,0,.25) for i in (0,2,4)],drill_plated=True)
    silk=Layer("silk","底层丝印",draws=[Draw(Point(1.5,1.83),Point(2.4,1.83),Aperture(16,"C",.10))])
    copper.draws=[Draw(Point(4,2),Point(5,2),Aperture(12,"C",.11))]
    return Board(layers=[copper,mask,paste,drills,silk])

def test_defaults_pending_and_facts_enable_scoped_findings():
    b=board(); default=fg(b)
    assert all(default[k].status=="待补证据" for k in ("dip_smt","via_min","al_width","thin_vcut"))
    assert default["silk"].status=="风险候选"
    # Locate the intersection/nearest collision on copper and ink,
    # rather than the historical pad center (which is outside the ink).
    x,y=default["silk"].xy
    assert 1.7-1e-8<=x<=2.3+1e-8 and 1.8-1e-8<=y<=1.88+1e-8
    data=fg(b,Facts("铝基板","1.0","1.6",True,"V 割","底层"))
    assert "0.250" in data["via_min"].note and data["via_min"].status=="风险候选"
    assert "1.200 mm" in data["dip_smt"].note and data["dip_smt"].xy==(2.,0.)
    assert data["al_width"].status=="风险候选"
    assert fg(b,Facts(thickness_mm="0.8",split="V 割"))["thin_vcut"].status=="风险候选"

def test_guard_missing_input_or_invalid_board():
    b=board()
    b.layers[3].drill_plated=None
    assert fg(b,Facts(wave_side="底层"))["dip_smt"].status=="待补证据"
    b.layers=[l for l in b.layers if l.kind!="底层钢网"]
    assert fg(b,Facts(wave_side="底层"))["dip_smt"].status=="待补证据"
    b.preview_only_reason="preview only"
    assert fg(b)["silk"].status=="待补证据"

def test_csv_and_profile_validation(tmp_path):
    p=tmp_path/"rules.json"; p.write_text(json.dumps(catalog()),encoding="utf-8")
    data=load_catalog(p); result=tmp_path/"out.csv"
    write_review(result,review(board(),data,Facts()),{"silk":("人工确认不符合","=LOCAL()")})
    with result.open(encoding="utf-8-sig") as stream: rows=list(csv.reader(stream))
    assert len(rows)==len(data["rules"])+1 and rows[1][-2:]==["人工确认不符合","'=LOCAL()"]
    data["rules"][0].update(id="T21.02",title="丝印与焊盘（表21）",evidence="铜层；合并参考 §4.4.1")
    write_review(result,review(board(),data,Facts()),{})
    raw=result.read_text(encoding="utf-8-sig")
    assert all(label not in raw for label in ("表21","T21.02","§4.4.1","Fixture","PDF页","规则来源"))
    data["rules"].append(data["rules"][0]); p.write_text(json.dumps(data),encoding="utf-8")
    with pytest.raises(ValueError): load_catalog(p)

def test_dialog_review_and_manual_evidence():
    app=QApplication.instance() or QApplication([])
    b=board()
    canvas=SimpleNamespace(highlight_component=None,center_on=lambda *x:None,set_highlight=lambda x:None)
    d=CompanyDialog(None,SimpleNamespace(board=b,canvas=canvas),catalog())
    d.show(); app.processEvents()
    assert d.table.rowCount()==5
    d.table.selectRow(0)
    d.verdict.setCurrentText("人工确认不符合"); d.evidence.setText("现场量测"); d.record.click()
    assert d.manual["silk"]==("人工确认不符合","现场量测")
    d.wave.setCurrentIndex(2); d.thickness.setValue(.8); d.split.setCurrentIndex(1)
    assert not d.export.isEnabled()
    d.rerun.click()
    assert all(any(i["id"]==k and r.status=="风险候选" for i,r in d.report)
               for k in ("dip_smt","thin_vcut"))
    d.close()

def test_dfm_entry(monkeypatch, tmp_path):
    from pathlib import Path
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QTableWidget, QLabel
    from clearcam import dfm_ui, main_window as mw
    from clearcam.dfm_company_ui import CompanyPane
    app=QApplication.instance() or QApplication([])
    rule_path=tmp_path/"expected-rules.json"
    rule_path.write_text(json.dumps(catalog()),encoding="utf-8")
    monkeypatch.setattr(dfm_ui,"default_catalog",lambda: rule_path)
    w=mw.create_window(board())
    w.show()
    w.dfm_action.trigger()
    app.processEvents()
    d=app.activeModalWidget()
    assert d is not None and d.isMaximized()
    assert d.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint
    assert d.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    d.showMinimized()
    assert d.isMinimized()
    d.showNormal()
    assert not d.isMaximized()
    d.showMaximized()
    app.processEvents()
    pane=d.findChild(CompanyPane)
    assert pane is not None and not pane.isWindow() and not pane.isVisible()
    ipc=d.findChild(QTableWidget,"dfmIpcTable")
    assert ipc.rowCount()==0 and not ipc.isVisible()
    from PySide6.QtWidgets import QCheckBox
    d.findChild(QCheckBox, "dfmBatchEnabled").setChecked(False)
    start=d.findChild(QPushButton,"dfmStart")
    start.click()
    assert start.text()=="重新评审" and ipc.rowCount()>0 and len(pane.report)==5
    assert "本地清单：5 项" in d.findChild(QLabel,"dfmSummary").text()
    d.findChild(QPushButton,"dfmLocalToggle").click()
    app.processEvents()
    assert app.activeModalWidget() is d and pane.isVisible() and pane.table.rowCount()==5
    assert not pane.facts_panel.isVisible()
    next(b for b in d.findChildren(QPushButton) if b.text()=="工艺参数").click()
    assert pane.facts_panel.isVisible()
    pane.thickness.setValue(0.8)
    assert pane.dirty and not pane.export.isEnabled()
    start.click()
    assert not pane.dirty and pane.export.isEnabled()
    d.reject(); w.close()

def test_all_sources_share_one_visible_table(monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QTableWidget
    from clearcam import dfm_ui, main_window as mw
    from clearcam.dfm_company_ui import CompanyPane
    import csv
    app = QApplication.instance() or QApplication([])
    config = QSettings(str(tmp_path/"settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(mw, "_settings", lambda:config)
    path = tmp_path/"profile.json"
    path.write_text(json.dumps(catalog()),encoding="utf-8")
    monkeypatch.setattr(dfm_ui, "default_catalog", lambda:path)
    window = mw.create_window(board()); window.show(); window.dfm_action.trigger()
    app.processEvents()
    d = app.activeModalWidget()
    try:
        d.findChild(QCheckBox, "dfmBatchEnabled").setChecked(False)
        d.findChild(QPushButton, "dfmStart").click()
        app.processEvents()
        table = d.findChild(QTableWidget, "dfmUnifiedResults")
        assert [t for t in d.findChildren(QTableWidget) if t.isVisible()] == [table]
        assert any(table.item(i,0).text()=="本地工艺" for i in range(table.rowCount()))
        i = next(i for i in range(table.rowCount()) if table.item(i,0).text()=="本地工艺")
        table.selectRow(i)
        pane = d.findChild(CompanyPane)
        assert pane.isVisible() and not pane.table.isVisible() and pane.selected
        assert table.horizontalHeaderItem(3).text()=="AI 初审"
        assert table.horizontalHeaderItem(4).text()=="人工复核结论"
        assert not any("AI 解读报告" in b.text() for b in d.findChildren(QPushButton))
        report = tmp_path/"combined.csv"
        monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a:(str(report),""))
        d.findChild(QPushButton,"dfmExport").click()
        with report.open(encoding="utf-8-sig") as f:
            rows=list(csv.reader(f))
        assert len(rows)==table.rowCount()+1 and all(len(row)==20 for row in rows)
        assert {row[0] for row in rows[1:]}=={"IPC 预检","PCBA 本地","本地工艺"}
        assert {row[0] for row in rows[1:]}=={table.item(i,0).text() for i in range(table.rowCount())}
        view=d.findChild(QComboBox,"dfmUnifiedFilter")
        view.setCurrentIndex(view.findData("local"))
        assert table.rowCount()==5
    finally:
        d.reject();window.close()

def test_finished_via_threshold_closes_only_verified_dedicated_layer():
 b=board()
 f=Facts(thickness_mm="1.0",drill_role_confirmed=True)
 r=fg(b,f)["via_min"]
 assert r.status=="规则判定符合" and r.measured=="0.250 mm" and r.limit=="≥0.2 mm"
 assert fg(b,Facts(thickness_mm="1.0"))["via_min"].status=="待补证据"
 b.layers[3].drill_plated=None
 assert fg(b,f)["via_min"].status=="待补证据"
