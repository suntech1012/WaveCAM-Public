import csv
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QTableWidget

from clearcam import dfm_ui
from clearcam.dfm_bom import BomError, read_bom, review_rows
from test_simulate import sim_board


def test_csv_checks_counts_duplicate_and_dnp(tmp_path):
    p=tmp_path/"bom.csv"
    p.write_text('产品清单\n位号,单板用量,不装\n"R1-R3",3,否\n"R2,R7",1,是\n"C1;C2",1,否\n"U9",1,否\n,3,否\n',encoding="utf-8-sig")
    report=read_bom(p)
    assert (report.lines,report.fitted,report.dnp)==(5,5,1)
    s="\n".join(x[2] for x in report.issues)
    assert "R2 重复" in s and "同时被列为" in s
    assert "数量 1" in s and "有 2 个" in s and "无可识别位号" in s
    assert all(r[5] is None and r[6] is None for r in review_rows(report))


def test_xlsx_finds_visible_bom_and_reads_zero(tmp_path):
    from openpyxl import Workbook
    book=Workbook()
    book.active.title="说明"
    book.active.append(["该页不是 BOM"])
    active=book.create_sheet("装配清单")
    active.append(["RefDes","Qty","Populate"])
    active.append(["R01-R02",2,1])
    active.append(["U1",0,0])
    p=tmp_path/"bom.xlsx"
    book.save(p)
    report=read_bom(p)
    assert (report.lines,report.fitted,report.dnp)==(2,2,1)
    assert not report.issues and not report.notes


def test_ambiguous_workbook_and_no_header(tmp_path):
    from openpyxl import Workbook
    book=Workbook()
    for sheet in (book.active,book.create_sheet()):
        sheet.append(["位号","数量"])
        sheet.append(["R1",1])
    p=tmp_path/"ambiguous.xlsx"
    book.save(p)
    with pytest.raises(BomError,match="一张"):
        read_bom(p)
    p=tmp_path/"bad.csv"
    p.write_text("Item,Name\n1,R1",encoding="utf-8")
    with pytest.raises(BomError,match="位号列"):
        read_bom(p)


def test_malformed_ranges_do_not_fake_mismatches(tmp_path):
    p=tmp_path/"bom.tsv"
    p.write_text("RefDes\tQty\nR2-C5\t8\nC1-C999999\t30\nR1\t0\n",encoding="utf-8")
    report=read_bom(p)
    assert report.fitted==1
    assert sum("未识别" in x[2] and "位号写法" in x[2] for x in report.issues)==2
    assert sum("但可识别" in x[2] for x in report.issues)==1


def test_bom_ui_does_not_change_or_send_geometry(tmp_path,monkeypatch):
    from clearcam import main_window as mw
    app=QApplication.instance() or QApplication([])
    settings=QSettings(str(tmp_path/"settings.ini"),QSettings.Format.IniFormat)
    monkeypatch.setattr(mw,"_settings",lambda:settings)
    p=tmp_path/"only-local.csv"
    p.write_text("RefDes,Qty,DNP\nPRIVATE90,2,No\nR3,1,Yes\n",encoding="utf-8")
    base=("待复核","孔环",None,None,"",None,None,"","","","","Class 2")
    analyze=Mock(return_value=[base])
    monkeypatch.setattr(dfm_ui,"analyze",analyze)
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *a,**kw:(str(p),""))
    monkeypatch.setattr(dfm_ui,"default_catalog",lambda:tmp_path/"no-rules.json")
    w=mw.create_window(sim_board())
    w.dfm_action.trigger()
    app.processEvents()
    d=app.activeModalWidget()
    from PySide6.QtWidgets import QCheckBox
    d.findChild(QCheckBox, 'dfmBatchEnabled').setChecked(False)
    d.findChild(QPushButton, 'dfmStart').click()
    table=d.findChild(QTableWidget)
    entries={b.text():b for b in d.findChildren(QPushButton)}
    assert table.rowCount()==1 and not entries["移除 BOM"].isEnabled()
    entries["导入 BOM（可选）"].click()
    assert table.rowCount()==3 and analyze.call_count==2
    assert analyze.call_args.kwargs["bom"] is not None
    assert analyze.return_value==[base]
    assert table.item(0,1).text()=="孔环" and table.item(1,1).text()=="BOM 资料核对"
    assert "AI 解读报告" not in entries
    out=tmp_path/"audit.csv"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a,**kw:(str(out),""))
    entries["导出评审 CSV"].click()
    with out.open(encoding="utf-8-sig") as f:
        saved=list(csv.reader(f))
    assert len(saved)==4 and saved[-1][1]=="BOM 资料核对"
    entries["移除 BOM"].click()
    assert not entries["移除 BOM"].isEnabled() and table.rowCount()==1
    assert analyze.call_count==3 and analyze.call_args.kwargs["bom"] is None
    d.reject()
    w.close()
