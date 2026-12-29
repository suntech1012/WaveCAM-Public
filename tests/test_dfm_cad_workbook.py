from pathlib import Path
from openpyxl import load_workbook
import pytest
from clearcam.dfm_cad_workbook import create_template,load_cad_workbook,merge_cad_workbook
from clearcam.model import Bounds

def prepared(tmp_path):
 f=tmp_path/"cad.xlsx";create_template(f);wb=load_workbook(f);wb["Info"]["B3"]="SYNTHETIC-R1";return f,wb

def test_batch_import_complete_mark_and_partial_smd_and_replacement(tmp_path):
 f,wb=prepared(tmp_path)
 wb["Coverage"]["B2"]="yes"
 wb["Mark"].append(["top",1,2,"global","FID",True])
 wb["SMDPad"].append(["R1","1","top",3,4,True,False,False])
 wb.save(f)
 result=load_cad_workbook(f,board_bounds=Bounds(0,0,10,10))
 assert result["coverage"]["fiducials"] and not result["coverage"]["cad_smd_pads"]
 assert result["records"]["fiducials"][0]["xy"]==[1,2]
 original={"components":[{"ref":"R1","mount":"SMT"}],"process":{"wave":True},"smd_pads":[{"ref":"OLD"}],"cad_test_points":[{"xy":[0,0]}],"coverage":{"components":True,"cad_test_points":True}}
 with pytest.raises(ValueError):merge_cad_workbook(original,result)
 updated=merge_cad_workbook(original,result,confirmed=True)
 assert updated["coverage"]["components"] and updated["process"]["wave"]
 assert updated["cad_test_points"]==[] and not updated["coverage"]["cad_test_points"] and "smd_pads" not in updated
 assert original["smd_pads"] and original["cad_test_points"]

def test_coverage_and_physical_leads_replace(tmp_path):
 f,wb=prepared(tmp_path)
 for row in wb["Coverage"].iter_rows(min_row=2):
  if row[0].value in {"HoleConnection","PhysicalLead","WireEnd"}:row[1].value="yes"
 wb["HoleConnection"].append(["lead","J1","L1",1,2,.7])
 wb["HoleConnection"].append(["wire",None,"W1",1,2,.7])
 wb["PhysicalLead"].append(["J1","L1"]);wb["WireEnd"].append(["W1"]);wb.save(f)
 r=load_cad_workbook(f)
 e=merge_cad_workbook({"components":[{"ref":"J1","mount":"DIP","physical_lead_ids":["OLD"]}],"coverage":{"components":True}},r,confirmed=True)
 assert e["coverage"]["cad_hole_connections"] and e["components"][0]["physical_lead_ids"]==["L1"]
 assert e["process"]["wire_end_ids"]==["W1"]
 e=merge_cad_workbook({"components":[{"ref":"J2","mount":"DIP","physical_lead_ids":["OLD"]}]},r,confirmed=True)
 assert not e["coverage"]["cad_hole_connections"] and "physical_lead_ids" not in e["components"][0]

@pytest.mark.parametrize("wrong",["formula","out_of_bounds","duplicate","header","unknown_sheet","hidden","empty_info","missing_revision"])
def test_reject_ambiguous_or_invalid_workbooks(tmp_path,wrong):
 f,wb=prepared(tmp_path)
 if wrong=="formula":wb["Mark"].append(["top","=1+1",2,"global","FID",True])
 elif wrong=="out_of_bounds":wb["Mark"].append(["top",100,2,"global","FID",True])
 elif wrong=="duplicate":
  for i in range(2):wb["Mark"].append(["top",1,2,"global","FID",True])
 elif wrong=="header":wb["Mark"]["A1"]="Wrong"
 elif wrong=="unknown_sheet":wb.create_sheet("Unexpected")
 elif wrong=="hidden":wb["Mark"].sheet_state="hidden"
 elif wrong=="empty_info":wb.remove(wb["Info"]);wb.create_sheet("Info")
 elif wrong=="missing_revision":wb["Info"]["B3"]=""
 wb.save(f)
 with pytest.raises(ValueError):load_cad_workbook(f,board_bounds=Bounds(0,0,10,10))

def test_ui_applies_only_after_explicit_version_confirmation(tmp_path,monkeypatch):
 from types import SimpleNamespace
 from unittest.mock import Mock
 from PySide6.QtWidgets import QFileDialog,QMessageBox
 from clearcam.dfm_company_ui import CompanyPane
 from clearcam.model import Board
 f,wb=prepared(tmp_path);wb["Mark"].append(["top",1,2,"global","FID",True]);wb.save(f)
 ui=SimpleNamespace(board=Board(),full_evidence={"process":{"wave":True}},_dirty=Mock())
 monkeypatch.setattr(QFileDialog,"getOpenFileName",Mock(return_value=(str(f),"")))
 q=Mock(return_value=QMessageBox.StandardButton.No)
 monkeypatch.setattr(QMessageBox,"question",q);monkeypatch.setattr(QMessageBox,"information",Mock());monkeypatch.setattr(QMessageBox,"warning",Mock(side_effect=AssertionError("unexpected error")))
 CompanyPane.import_cad_workbook(ui)
 assert ui.full_evidence=={"process":{"wave":True}}
 q.return_value=QMessageBox.StandardButton.Yes;CompanyPane.import_cad_workbook(ui)
 assert ui.full_evidence["fiducials"][0]["cad_name"]=="FID" and ui.full_evidence["process"]["wave"]
 ui._dirty.assert_called_once()


def test_specific_sot89_pad_object_continuity(tmp_path):
 from clearcam.model import Board,Layer,Flash,Point,Aperture
 from clearcam.dfm_focus import Snapshot
 from clearcam.dfm_cad_checks import sot89_middle_pad
 f,wb=prepared(tmp_path)
 for row in wb["Coverage"].iter_rows(min_row=2):
  if row[0].value=="SOT89Pad":row[1].value="yes"
 wb["SOT89Pad"].append(["U1","SOT-89-SGM2205","2","top",2,2,"OBJ-A"]);wb.save(f)
 data=merge_cad_workbook({"components":[{"ref":"U1","mount":"SMT","side":"top"}],"coverage":{"components":True}},load_cad_workbook(f),confirmed=True)
 pad=Flash(Point(2,2),Aperture(3,"R",1,1),component_ref="U1",pin_number="2")
 b=Board(layers=[Layer("top","顶层线路",flashes=[pad])])
 assert sot89_middle_pad(Snapshot(b),data).status=="规则判定符合"
 b.layers[0].flashes.append(Flash(Point(4,2),Aperture(3,"R",1,1),component_ref="U1",pin_number="2"))
 data["cad_sot89_pads"].append(dict(data["cad_sot89_pads"][0],xy=[4,2],object_id="OBJ-B"))
 assert sot89_middle_pad(Snapshot(b),data).status=="风险候选"
 data["cad_sot89_pads"].pop()
 assert sot89_middle_pad(Snapshot(b),data).status=="已实测·待补证据"
 data["coverage"]["cad_sot89_pads"]=False
 assert sot89_middle_pad(Snapshot(b),data).status=="已实测·待补证据"
 b.layers[0].flashes=[Flash(Point(2,2),Aperture(3,"R",1,1))]
 assert sot89_middle_pad(Snapshot(b),data) is None
