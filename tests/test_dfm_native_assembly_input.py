import pytest
from clearcam.dfm_source_association import read_native_placement
from clearcam.dfm_project import read_rows,load_assembly,material_code

def test_altium_tab_native_coordinate_layers_and_explicit_mm(tmp_path):
    p=tmp_path/"Pick Place.txt"
    p.write_text("Designator\tComment\tLayer\tFootprint\tCenter-X(mm)\tCenter-Y(mm)\tRotation\n"
                 'R1\t"RES 1K"\tTopLayer\tR0603\t1.25mm\t2.5mm\t90°\n'
                 'J1\t"CONN"\tBottomLayer\tPTH\t3mm\t4mm\t0\n',encoding="utf8")
    r=read_native_placement(p,"mm")
    assert r[0]["side"]=="top" and r[0]["x_mm"]==1.25 and r[0]["rotation_raw"]==90
    assert r[1]["side"]=="bottom"
    with pytest.raises(ValueError):read_native_placement(p,"mil")

def test_altium_whitespace_quoted_native(tmp_path):
    p=tmp_path/"Pick Place.txt"
    p.write_text('Designator Comment Layer Footprint Center-X Center-Y Rotation\nR1 "RES 1K" TopLayer R0603 100mil 200mil 90\n',encoding="utf8")
    r=read_native_placement(p,"mil")[0]
    assert r["x_mm"]==pytest.approx(2.54) and r["y_mm"]==pytest.approx(5.08)

def test_ambiguous_or_invalid_native_not_assumed(tmp_path):
    p=tmp_path/"bad.txt";p.write_text('Designator Layer Center-X Center-Y Rotation\nR1 Unknown 1 2 0\n',encoding="utf8")
    assert "issue" in read_native_placement(p,"mm")[0]
    p.write_text("R1 R0603 TopLayer 1 2 0",encoding="utf8")
    with pytest.raises(ValueError):read_native_placement(p,"mm")

def test_selective_large_master_keeps_relevant_duplicates(tmp_path):
    p=tmp_path/"PLM.csv"
    with p.open("w",encoding="utf8") as f:
        f.write("编号,安装类型\n")
        for i in range(31000):f.write(f"X{i},SMD\n")
        f.write("P1,PC Pin\nP1,Axial\n")
    r=read_rows(p,("code",),("mount",),wanted_codes={"P1"})
    assert r==[{"code":"P1","mount":"PC Pin"},{"code":"P1","mount":"Axial"}]

def test_native_coordinate_and_material_complete_association(tmp_path):
    bom=tmp_path/"BOM.csv";bom.write_text("物料编码,位号,数量,DNP\nP1,R1,1,no\nP2,J1,1,no\n",encoding="utf8")
    place=tmp_path/"Pick Place.txt";place.write_text("Designator\tLayer\tCenter-X(mm)\tCenter-Y(mm)\tRotation\nR1\tTopLayer\t1\t2\t0\nJ1\tBottomLayer\t3\t4\t90\n",encoding="utf8")
    master=tmp_path/"PLM.csv";master.write_text("编号,安装类型,器件类别,本体宽度mm,本体长度mm,本体高度mm\nP1,SMD,电阻,1,2,1\nP2,PC Pin,连接器,2,4,3\nUNRELATED,SMD,电阻,1,1,1\n",encoding="utf8")
    a=load_assembly(bom,place,master,native_unit="mm",confirmed=True)
    assert a.fitted==2 and a.coverage and a.scope_coverage
    assert {x["mount"] for x in a.components}=={"SMT","DIP"}
    assert {x["material"] for x in a.components}=={"P1","P2"}
