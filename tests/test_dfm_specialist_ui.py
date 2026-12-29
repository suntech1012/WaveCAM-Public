import csv
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QPushButton
from clearcam.dfm_direct_geometry import DirectCheck,PASS,FAIL,UNKNOWN,NA
from clearcam.dfm_specialist_ui import (SpecialistDialog,collect,counts,select,export_specialist_csv,MEASURED)
def fixture():
    return (("Gerber", [DirectCheck("A",PASS,"1 mm","scope A"),DirectCheck("B",UNKNOWN,"—","missing")]),
            ("钢网",[DirectCheck("C",MEASURED,".20mm","limit missing"),DirectCheck("D",FAIL,".10mm","limit"),DirectCheck("E",NA,"空层","explicit")]))
def test_counts_and_distinct_statuses():
    e=collect(fixture());assert len(e)==5 and set(counts(e).values())=={1}
    assert {v.title for v in select(e,"钢网")}=={"C","D","E"}
    assert select(e,"钢网",PASS)==()
    assert collect((("test",[DirectCheck("F","unknown status","—","")]),))[0].state==UNKNOWN
def test_csv_separate_scope_and_injection(tmp_path):
    e=collect((("G",[DirectCheck("=FORMULA()",PASS,"1", "+DATA")]),))
    p=tmp_path/"out.csv";export_specialist_csv(p,e,"board")
    with p.open(encoding="utf-8-sig",newline="") as f:rows=list(csv.reader(f))
    assert len(rows)==2 and rows[1][3]=="'=FORMULA()" and rows[1][6]=="'+DATA"
    assert "不计入原评审父项通过率" in rows[1][-1]
def test_filters_and_exports(tmp_path):
    app=QApplication.instance() or QApplication([])
    d=SpecialistDialog(None,"public-test",fixture());d.show();app.processEvents()
    assert d.table.rowCount()==5 and "共 5 项" in d.findChild(__import__("PySide6.QtWidgets",fromlist=["QLabel"]).QLabel,"specialistSummary").text()
    d.group.setCurrentIndex(d.group.findData("钢网"))
    d.state.setCurrentIndex(d.state.findData(FAIL))
    assert d.table.rowCount()==1 and ".10mm" in d.detail.toPlainText()
    p=tmp_path/"filtered.csv"
    with patch("clearcam.dfm_specialist_ui.QFileDialog.getSaveFileName",return_value=(str(p),"")):
        d.findChild(QPushButton,"specialistExportFiltered").click()
    assert len(list(csv.reader(p.open(encoding="utf-8-sig"))))==2
    p=tmp_path/"all.csv"
    with patch("clearcam.dfm_specialist_ui.QFileDialog.getSaveFileName",return_value=(str(p),"")):
        d.findChild(QPushButton,"specialistExportAll").click()
    assert len(list(csv.reader(p.open(encoding="utf-8-sig"))))==6
    d.state.setCurrentIndex(d.state.findData(PASS));assert d.table.rowCount()==0
    assert "无结果" in d.detail.toPlainText()
    d.close()
