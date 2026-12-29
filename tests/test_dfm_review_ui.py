"""Offscreen UI contract. Only synthetic data and an absent catalog."""
import csv
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication,QTableWidget,QComboBox,QPushButton,
    QTabBar,QLabel,QPlainTextEdit,QCheckBox,QScrollArea)
from clearcam import main_window,dfm_ui
from clearcam.model import Board
from clearcam.dfm_review_style import bucket,category
from test_post import board,mounted


@pytest.fixture
def review(tmp_path):
    app=QApplication.instance() or QApplication([])
    from PySide6.QtGui import QFontDatabase,QFont,QFontMetrics
    if not QFontMetrics(app.font()).inFont("测"):
        for font in ("msyh.ttc","msyhbd.ttc","segoeui.ttf"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/"+font)
        app.setFont(QFont("Microsoft YaHei UI",10))
    if os.getenv("WAVECAM_CAPTURE")=="1":
        assert QFontMetrics(QFont("Microsoft YaHei UI")).inFont("测"), QFontDatabase.families()[:20]
    with patch.object(main_window,"_settings") as settings, patch.object(
            dfm_ui,"default_catalog",return_value=tmp_path/"absent"):
        settings.return_value.value.side_effect=lambda key,default,**kw:default
        window=main_window.MainWindow()
        window.show()
        def show(sample):
            sample.name="WC-24   ·   Sensor Hub Rev. B"
            window.set_board(sample)
            next(a for a in window.analysis_btn.menu().actions() if a.text()=="DFM 评审").trigger()
            app.processEvents()
            d=app.activeModalWidget()
            assert d.isMaximized()
            for flag in (Qt.WindowMinimizeButtonHint,Qt.WindowMaximizeButtonHint):
                assert d.windowFlags() & flag
            d.findChild(QCheckBox,"dfmBatchEnabled").setChecked(False)
            d.showNormal()
            return d
        try:
            yield app,window,show
        finally:
            d=app.activeModalWidget()
            if d:
                d.reject()
            window.close()
            app.processEvents()


def grab(d,name):
    if os.getenv("WAVECAM_CAPTURE")=="1":
        path=Path(__file__).resolve().parents[1]/"ui-review"
        path.mkdir(exist_ok=True)
        assert path.resolve().parent==Path(__file__).resolve().parents[1]
        assert d.grab().save(str(path/(name+".png")))


def test_dialog(review,tmp_path):
    app,w,show=review
    sample,_=mounted(tmp_path)
    d=show(sample)
    d.resize(1280,720)
    app.processEvents()
    assert d.findChild(QLabel,"emptyTitle").isVisible()
    assert d.findChild(QScrollArea).horizontalScrollBar().maximum()==0
    grab(d,"dfm-before-review")
    start=d.findChild(QPushButton,"dfmStart")
    with patch.object(dfm_ui.QFileDialog,"getOpenFileName",return_value=(str(tmp_path/"parts.csv"),"")):
        next(x for x in d.findChildren(QPushButton) if x.text()=="导入 BOM（可选）").click()
    start.click()
    app.processEvents()
    t=d.findChild(QTableWidget,"dfmUnifiedResults")
    tabs=d.findChild(QTabBar,"dfmCategory")
    modes=d.findChild(QComboBox,"dfmUnifiedFilter")
    assert start.text()=="重新评审" and t.rowCount()>0
    total=t.rowCount()
    assert t.height()>300
    risk=d.findChild(QPushButton,"metric_risks")
    risk.click()
    assert risk.count.text()==str(t.rowCount())
    risk.click()
    assert t.rowCount()==total
    measured=d.findChild(QPushButton,"metric_measured")
    measured.click()
    assert int(measured.count.text())==t.rowCount()>0
    tabs.setCurrentIndex(next(i for i in range(tabs.count()) if tabs.tabData(i)=="test"))
    assert all(t.item(i,1).text().startswith("ICT") for i in range(t.rowCount()))
    assert t.rowCount()>=4
    t.horizontalHeader().sectionClicked.emit(6)
    values=[float(t.item(i,6).text().split()[0]) for i in range(t.rowCount())]
    assert values==sorted(values)
    i=next(i for i in range(t.rowCount()) if "中心间距" in t.item(i,1).text())
    t.setCurrentCell(i,1)
    app.processEvents()
    assert w.canvas.highlight_component.x==2
    assert "中心间距" in d.findChild(QPlainTextEdit,"dfmEvidence").toPlainText()
    dst=tmp_path/"rows.csv"
    with patch.object(dfm_ui.QFileDialog,"getSaveFileName",return_value=(str(dst),"")):
        d.findChild(QPushButton,"dfmExport").click()
    with dst.open(encoding="utf-8-sig",newline="") as stream:
        assert len(list(csv.reader(stream)))==total+1
    tabs.setCurrentIndex(0)
    modes.setCurrentIndex(0)
    source=Path(__file__).resolve().parents[1]/"pcba-post.example.json"
    with patch.object(dfm_ui.QFileDialog,"getOpenFileName",return_value=(str(source),"")):
        d.findChild(QPushButton,"dfmGeometryImport").click()
    start.click()
    app.processEvents()
    risk.click()
    assert 0<t.rowCount()==int(risk.count.text())
    tabs.setCurrentIndex(4)
    assert t.rowCount()>0 and all(t.item(i,1).text().startswith("ICT") for i in range(t.rowCount()))
    tabs.setCurrentIndex(0)
    risk.click()
    i=next(i for i in range(t.rowCount()) if t.item(i,1).text()=="ICT 定心接触直径")
    t.setCurrentCell(i,1)
    d.resize(1920,1080)
    app.processEvents()
    grab(d,"dfm-results")
    d.resize(1280,720)
    d.setStyleSheet(d.styleSheet()+"\nQWidget {font-size:16px;}")
    app.processEvents()
    assert t.fontMetrics().horizontalAdvance(t.item(i,6).text())+20 <= t.columnWidth(6)
    assert "限值 1.2 mm" in d.findChild(QPlainTextEdit,"dfmEvidence").toPlainText()
    grab(d,"dfm-large-font")
    assert d.findChild(QScrollArea).horizontalScrollBar().maximum()==0
    d.resize(940,580)
    app.processEvents()
    assert start.isVisible() and t.height()>=145
    assert d.findChild(QScrollArea).horizontalScrollBar().maximum()==0
    tabs.setCurrentIndex(1)
    assert d.findChild(QLabel,"emptyTitle").isVisible()


def test_smt_dip_atomic_dialog(review):
    from test_dfm_smt_dip_direct import fixture
    app,w,show=review
    d=show(fixture())
    d.findChild(QPushButton,"dfmStart").click()
    app.processEvents()
    b=d.findChild(QPushButton,"dfmSmtDipDirect")
    assert b.isVisible() and "符合 2" in b.text() and "待证据 1" in b.text()
    with patch.object(dfm_ui.QMessageBox,"information") as show_result:
        b.click()
        assert show_result.call_count==1
        msg=show_result.call_args.args[2]
        assert "1.000000 mm" in msg and "本体" in msg and "不代表" in msg


def test_ict_stencil_atomic_dialog(review):
    from test_dfm_ict_direct import fixture as ict_fixture
    from test_dfm_stencil_direct import fixture as stencil_fixture
    app,w,show=review
    sample=ict_fixture()
    sample.layers.extend(stencil_fixture().layers)
    d=show(sample)
    d.findChild(QPushButton,"dfmStart").click();app.processEvents()
    for name,needle in (("dfmIctDirect","露铜接触"),("dfmStencilDirect","最小A/P")):
        b=d.findChild(QPushButton,name)
        assert b.isVisible()
        with patch.object(dfm_ui.QMessageBox,"information") as msg:
            b.click()
            assert needle in msg.call_args.args[2]


def test_specialist_overview_does_not_change_parent_report(review,tmp_path):
    from test_dfm_stencil_direct import fixture
    app,w,show=review
    d=show(fixture())
    d.findChild(QPushButton,"dfmStart").click();app.processEvents()
    t=d.findChild(QTableWidget,"dfmUnifiedResults");n=t.rowCount()
    from clearcam.dfm_specialist_ui import SpecialistDialog
    b=d.findChild(QPushButton,"dfmDirectGeometry")
    assert b.isVisible() and "31 项" in b.text()
    def verify(self):
        assert len(self.entries)==31
        assert {e.group for e in self.entries}=={"Gerber几何","Mark","密脚DIP","SMT/DIP净距","ICT测试点","钢网及CAD意图"}
        assert t.rowCount()==n
        return 0
    with patch.object(SpecialistDialog,"exec",verify):
        b.click()
    assert t.rowCount()==n


def test_empty(review):
    app,w,show=review
    d=show(Board())
    app.processEvents()
    assert d.findChild(QPushButton,"dfmStart").isEnabled()
    assert "尚未加载" in d.findChild(QLabel,"emptyTitle").text()
    d.findChild(QPushButton,"dfmStart").click()
    assert d.findChild(QPushButton,"metric_measured").count.text()=="0"


@pytest.mark.parametrize("state,expected",[("问题","risks"),("警示","risks"),("风险候选","risks"),
    ("候选实测","review"),("待补证据","review"),("未配置","unset"),("不适用","na"),
    ("未识别","review"),("范围内未见异常","ok")])
def test_semantics(state,expected):
    assert bucket(("","",state,"","",""))==expected
    assert category("未来新项")=="other"

def test_unresolved_cannot_hide_missing_and_risk():
    from clearcam.dfm_review_style import unresolved
    for state in ("风险候选","待补证据","已实测·待补证据","算法待实现/专项确认","未配置"):
        assert unresolved(("","",state,"","未评审",""))
    for state in ("规则判定符合","规则判定不符合","条件不适用"):
        assert not unresolved(("","",state,"","未评审",""))
