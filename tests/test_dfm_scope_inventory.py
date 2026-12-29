from clearcam.dfm_scope_inventory import scope_flags

def test_absence_requires_explicit_covered_trait():
    e={"coverage":{"assembly_scope":True},"assembly_scope":[{"ref":"U1","material":"1","mount":"SMT","family":"ic"}]}
    assert scope_flags(e)=={"smt":True,"dip":False}
    e["assembly_scope"][0]["bga"]=False
    assert scope_flags(e)["bga"] is False
    e["assembly_scope"].append({"ref":"U2","material":"2","mount":"SMT"})
    assert "bga" not in scope_flags(e)
    e["assembly_scope"][1]["bga"]=True
    assert scope_flags(e)["bga"] is True

def test_conflict_and_incomplete_do_not_assert_absence():
    e={"coverage":{"assembly_scope":True,"components":True},
       "assembly_scope":[{"ref":"R1","material":"1","mount":"SMT","bga":False}],
       "components":[{"ref":"R1","mount":"DIP","family":"BGA"}]}
    assert scope_flags(e)["smt"] and scope_flags(e)["dip"] and scope_flags(e)["bga"]
    e["components"]=[{"ref":"R2","mount":"SMT","family":"resistor","bga":False}]
    assert scope_flags(e)=={"smt":True}
    e["coverage"]["assembly_scope"]=False
    e["components"]=[]
    assert scope_flags(e)=={"smt":True}

def test_exact_trait_routing():
    from clearcam.dfm_full import enrich_review
    from clearcam.dfm_company import Facts,Result,PENDING
    from clearcam.model import Board
    e={"coverage":{"assembly_scope":True},"assembly_scope":[{"ref":"U1","material":"1","mount":"SMT","bga":False,"small_two_terminal":False,"moisture":False}]}
    rows=[(dict(id=str(i),title="fixture",scope=scope,evidence="fixture",check=""),Result(PENDING,"missing"))
          for i,scope in enumerate(("有插件","含 BGA","有湿敏器件","0603 及以下器件","采用波峰焊","有 SMT 器件"))]
    assert [r.status for _,r in enrich_review(Board(),rows,Facts(),evidence=e)]==["条件不适用"]*4+[PENDING]*2


def test_optional_coordinates_ui_replaces_previous_scope(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PySide6.QtWidgets import QFileDialog,QMessageBox
    from clearcam.dfm_company_ui import CompanyPane
    from clearcam.model import Board
    bom=tmp_path/"bom.csv";bom.write_text("RefDes,Material Code,DNP,Qty\nR1,00123,no,1\n",encoding="utf-8")
    lib=tmp_path/"lib.csv";lib.write_text("Material Code,Mount Type,BGA Package\n00123,SMT,no\n",encoding="utf-8")
    data={"components":[{"ref":"OLD"}],"assembly_scope":[{"ref":"OLD"}],"cad_hole_connections":[{"ref":"OLD"}],"coverage":{"components":True,"assembly_scope":True,"cad_hole_connections":True}}
    ui=SimpleNamespace(board=Board(),full_evidence=data,_dirty=Mock())
    monkeypatch.setattr(QFileDialog,"getOpenFileName",Mock(side_effect=[(str(bom),""),("",""),(str(lib),"")]))
    monkeypatch.setattr(QMessageBox,"question",Mock(return_value=QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox,"information",Mock())
    monkeypatch.setattr(QMessageBox,"warning",Mock(side_effect=AssertionError("unexpected failure")))
    CompanyPane.import_assembly(ui)
    assert data["components"]==[] and data["coverage"]["components"] is False
    assert data["assembly_scope"][0]["ref"]=="R1" and data["coverage"]["assembly_scope"] is True
    assert "cad_hole_connections" not in data and "cad_hole_connections" not in data["coverage"]
    ui._dirty.assert_called_once()
