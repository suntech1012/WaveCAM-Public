"""Synthetic focused DFM regression; never read a real local rule pack in tests."""
from pathlib import Path
import json
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QTableWidget
from PySide6.QtGui import QFont,QFontDatabase
from clearcam import dfm_focus,dfm_ui,main_window
from clearcam.dfm_focus import review_focus,load_focus_profile,RISK,MEASURED,MISSING,NA,ADVICE
from test_post import board

def profile():
    # Deliberately synthetic thresholds (not manufacturing guidance).
    keys="fid_d fid_window fid_edge fid_preferred fid_min fid_max laser_size smt_same smt_height_factor connector_clear varistor_clear probe_low probe_high probe_height probe_sensitive probe_bga coat_clear edge_normal edge_sensitive edge_bga edge_test wave_height wave_low wave_high wave_preferred polarity_gap silk_height bridge_pitch bridge_gap thermal_length thermal_width thermal_hole thermal_hole_gap ring_small ring_medium ring_large ring_d_small ring_d_medium".split()
    t={k:0.42 for k in keys}
    t.update(fid_min=2,fid_max=4,round_pin=[[1.7,.11,.29],[999,.4,.7]], square_pin=[.11,.29],rect_pin_small=[.11,.29],rect_pin_large=[.31,.49],pitch_standard=[4,8],pitch_caps=[[4,1.6],[8,4]])
    return dict(schema=1,source="synthetic",rules=[dict(id=i,title=f"Rule {i}",content="Synthetic") for i in range(1,17)],thresholds=t)

def test_focus_engine(tmp_path):
    p=tmp_path/"focus.json";p.write_text(json.dumps(profile()),encoding="utf-8")
    data=load_focus_profile(p)
    r=review_focus(board(),data)
    assert len(r)==16 and [x.key for x in r]==list(range(1,17))
    assert r[1].status==MISSING and r[4].status==MISSING
    assert r[8].status==MISSING and r[10].status==MISSING
    assert not any(x.status==dfm_focus.OK for x in r)
    r=review_focus(board(),data,dict(process=dict(wave=False,coating=False)))
    assert r[4].status==NA and r[7].status==NA
    assert len(r)==16
    r=review_focus(board(),data,dict(components=[
      dict(ref="A",side="top",xy=[2,2],size=[1,1],mount="SMT",family="resistor"),
      dict(ref="B",side="top",xy=[3.1,2],size=[1,1],mount="SMT",family="resistor")
    ],coverage=dict(components=True)))
    assert r[2].status==RISK
    assert "0.100" in r[2].measurement
    r=review_focus(board(),data,dict(components=[
      dict(ref="A",side="top",xy=[2,2],size=[1,1],mount="SMT",family="resistor"),
      dict(ref="B",side="top",xy=[4,2],size=[1,1],mount="SMT",family="resistor")
    ],coverage=dict(components=True)))
    assert r[2].status==dfm_focus.OK

def test_focus_view(tmp_path,monkeypatch):
    p=tmp_path/"focus.json";p.write_text(json.dumps(profile()),encoding="utf-8")
    monkeypatch.setattr(dfm_focus,"default_focus_profile",lambda:p)
    app=QApplication.instance() or QApplication([])
    for f in ("msyh.ttc","msyhbd.ttc","segoeui.ttf"):QFontDatabase.addApplicationFont("C:/Windows/Fonts/"+f)
    app.setFont(QFont("Microsoft YaHei UI",10))
    w=main_window.MainWindow();w.set_board(board());w.show()
    try:
        dfm_ui.show_dfm(w,focused=True)
        app.processEvents();d=app.activeModalWidget();assert d and d.isMaximized()
        b=d.findChild(QPushButton,"dfmStart");b.click();app.processEvents()
        assert d.findChild(QTableWidget,"dfmUnifiedResults").rowCount()==16
        assert "16" in d.windowTitle()
        d.reject();app.processEvents()
    finally:w.close();app.processEvents()
