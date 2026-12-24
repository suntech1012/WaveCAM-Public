"""Synthetic ICT, cutting, coating, rework and local dialog regressions."""
import csv
import json
from dataclasses import replace
from unittest.mock import patch

import pytest
from clearcam import dfm
from clearcam.centroid import parse_centroid_text
from clearcam.dfm_bom import read_bom
from clearcam.dfm_post import LABEL
from clearcam.gerber import GerberParser
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point


def rect(x,y,u,v):
    return [[x,y],[u,y],[u,v],[x,v]]


def pad(x,diameter=2,role="TESTPAD",y=2):
    return Flash(Point(x,y),Aperture(10,"C",diameter,pad_function=role))


def board():
    g = GerberParser().parse("%FSLAX36Y36*%%MOMM*%%TA.AperFunction,TestPad*%"
        "%ADD10C,2*%%TD*%D10*X2000000Y2000000D03*X6000000Y2000000D03*M02*","t.gtl")
    m = Layer("mask","顶层阻焊",file_polarity="negative",flashes=[pad(2,1),pad(6,3)])
    outline = Layer("outline","板框")
    for ring in ([[0,0],[12,0],[12,10],[4,10],[4,4],[0,4]],rect(8,5,9,6)):
        outline.draws.extend(Draw(Point(*a),Point(*b),Aperture(1,"C",.1))
                             for a,b in zip(ring,ring[1:]+ring[:1]))
    return Board(layers=[g,m,outline])


def data(**kwargs):
    return dict(source="synthetic",version="1",unit="mm",rules={},
                post=dict(frame="board_top_mm",**kwargs))


def rows(b=None,bom=None,**kw):
    return dfm.analyze(b or board(),data(**kw),bom=bom)


def get(result,key):
    return [r for r in result if r[1]==LABEL[key]]


def region(id,coords,side="top"):
    return dict(id=id,side=side,polygon=coords)


def mounted(tmp_path):
    b=board()
    b.components=parse_centroid_text("Designator,CenterXmm,CenterYmm,MountType,BodyWidthMM,BodyHeightMM,BoardCCWDeg,Side\n"
        "R1,4,2,SMT,2,1,90,Top\nR2,7,2,DIP,1,1,0,Top\nC1,5,2,SMT,1,1,0,Top\nU1,5,2,SMT,1,1,0,Bottom")
    p=tmp_path/"parts.csv"
    p.write_text("Ref,DNP\nR1,no\nR2,no\nC1,yes\nU1,no\n",encoding="utf8")
    return b,read_bom(p)


def test_x2_probe_center_gap_edge():
    result=rows(probe_mm=1.2,limits={"pitch":4.1,"gap":0})
    contact=get(result,"contact")
    assert contact[0][2]==pytest.approx(1,abs=.0003)
    assert contact[0][0]=="风险候选" and contact[1][2]==2
    assert get(result,"pitch")[0][:4]==("风险候选",LABEL["pitch"],4,4.1)
    assert get(result,"gap")[0][2]==pytest.approx(2.5,abs=.0003)
    assert get(result,"gap")[0][3] is None
    assert get(result,"edge")[0][2]==pytest.approx(1)
    assert all(len(r)==12 for r in result)


@pytest.mark.parametrize("role",["","VIAPAD","COMPONENTPAD"])
def test_unmarked_and_via(role):
    b=board()
    b.layers[0].flashes=[pad(2,role=role)]
    assert not any(r[2] for r in get(rows(b),"contact"))
    result=rows(b,points=[dict(id="TP1",xy=[2,2],side="top")])
    assert any(r[2] for r in get(result,"contact")) == (role=="")


def test_drill_and_mask_clear_excluded():
    b=board()
    b.layers.append(Layer("via","钻孔",flashes=[pad(2,.3)]))
    b.layers[1].flashes.append(replace(pad(6,.3),polarity="C"))
    assert all(r[2] is None for r in get(rows(b),"contact"))
    b.layers[1].flashes.append(pad(6,.4))
    assert get(rows(b),"contact")[-1][2]==pytest.approx(2)


def test_side_isolation():
    b=board()
    b.layers.extend([Layer("bottom","底层线路",flashes=[pad(2)]),
                     Layer("mb","底层阻焊",file_polarity="negative",flashes=[pad(2,3)])])
    r=rows(b,test_side="bottom")
    assert [x[4] for x in get(r,"contact")]==["底层"]
    assert not get(r,"pitch")


@pytest.mark.parametrize("x,y,expected",[(5,7,.75),(7,5.5,.75)])
def test_reentrant_edge_and_inner_cutout(x,y,expected):
    b=board()
    b.layers[0].flashes=[pad(x,.5,y=y)]
    b.layers[1].flashes=[pad(x,1,y=y)]
    assert get(rows(b),"edge")[0][2]==pytest.approx(expected)


@pytest.mark.parametrize("width,expected",[(None,1.5),(1,1),(4,0)])
def test_cut_width_and_placement(tmp_path,width,expected):
    b,bom=mounted(tmp_path)
    cut=dict(kind="vcut",id="V1",line=[[2,0],[2,5]])
    if width:
        cut["width_mm"]=width
    r=rows(b,bom,cuts=[cut])
    row=get(r,"cut")[0]
    assert row[2]==pytest.approx(expected)
    assert ("中心线" in row[8])==(width is None)
    assert "R1" in row[8] and row[5]==2
    assert get(r,"access")[0][2]==0
    assert not any(x[2] is not None for x in get(rows(b,bom),"cut"))


@pytest.mark.parametrize("start,gap,area",[(1,0,1),(2,0,0),(3,1,0)])
def test_planned_coating_contact(start,gap,area):
    r=rows(Board(),coat=[region("A",rect(0,0,2,2))],
           keepout=[region("K",rect(start,1,4,3)),region("B",rect(0,0,1,1),"bottom")])
    measured=[v for v in get(r,"coat") if v[2] is not None]
    assert len(measured)==1
    row=measured[0]
    assert row[2]==gap and f"重叠 {area} mm²" in row[8]
    assert row[5] is not None and (row[0]=="风险候选")== (gap==0)


def test_coating_uses_test_area_not_silk():
    r=rows(coat=[region("C",rect(1,1,3,3))])
    assert [v[2] for v in get(r,"coat")]==[0,2]
    assert all(v[2] is None for v in get(rows(),"coat"))


def test_rework_dnp_angle_and_duplicate(tmp_path):
    b,bom=mounted(tmp_path)
    tool=dict(ref="R1",side="top",polygon=rect(3,1,7,3))
    r=rows(b,bom,tools=[tool])
    assert get(r,"neighbour")[0][2]==pytest.approx(2)
    assert get(r,"rim")[0][2]==pytest.approx(1)
    assert get(r,"tool")[0][2]==0 and "R2" in get(r,"tool")[0][8]
    assert not any(v[2] is not None for v in get(rows(b,tools=[tool]),"tool"))
    b.components.append(b.components[0])
    assert get(rows(b,bom,tools=[tool]),"tool")[0][2] is None


def test_obstacle(tmp_path):
    b,bom=mounted(tmp_path)
    r=rows(b,bom,obstacles=[region("fixture",rect(5,1,6,3))])
    assert get(r,"neighbour")[0][2]==.5


@pytest.mark.parametrize("bad",[
    dict(probe_mm=-1),dict(probe_mm=True),dict(frame="private"),dict(test_side="private"),
    dict(limits={"pitch":float("nan")}),dict(limits={"unknown":1}),
    dict(cuts=[dict(id="private",kind="vcut",line=[[0,0],[0,0]])]),
    dict(tools=[dict(ref="private",side="top",polygon=[[0,0],[1,1],[2,2]])]),
    dict(points=[dict(id="private",side="top",xy=[1,"2"])]),
    dict(coat=[region("private",[[0,0],[1,1],[0,1],[1,0]])])])
def test_reject_invalid_without_echo(tmp_path,bad):
    path=tmp_path/"bad.json"
    obj=data()
    obj["post"].update(bad)
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError) as exc:
        dfm.load_rules(path)
    assert "private" not in str(exc.value)


def test_import_start_jump_export(tmp_path):
    from PySide6.QtWidgets import QApplication,QTableWidget,QPushButton,QCheckBox
    from clearcam import main_window,dfm_ui
    app=QApplication.instance() or QApplication([])
    path=tmp_path/"rules.json"
    path.write_text(json.dumps(data(probe_mm=1.2)))
    with patch.object(main_window,"_settings") as settings, patch.object(dfm_ui,"default_catalog",return_value=tmp_path/"absent"):
        settings.return_value.value.side_effect=lambda key,default,**kw:default
        w=main_window.MainWindow()
        w.set_board(board())
        w.show()
        dfm_ui.show_dfm(w)
        app.processEvents()
        d=app.activeModalWidget()
        try:
            d.findChild(QCheckBox,"dfmBatchEnabled").setChecked(False)
            with patch.object(dfm_ui.QFileDialog,"getOpenFileName",return_value=(str(path),"")):
                d.findChild(QPushButton,"dfmGeometryImport").click()
            d.findChild(QPushButton,"dfmStart").click()
            t=d.findChild(QTableWidget,"dfmUnifiedResults")
            i=next(i for i in range(t.rowCount()) if t.item(i,1).text()==LABEL["pitch"])
            t.setCurrentCell(i,1)
            app.processEvents()
            assert w.canvas.highlight_component.x==2
            dst=tmp_path/"post.csv"
            with patch.object(dfm_ui.QFileDialog,"getSaveFileName",return_value=(str(dst),"")):
                d.findChild(QPushButton,"dfmExport").click()
            with dst.open(encoding="utf-8-sig",newline="") as f:
                row=next(r for r in csv.reader(f) if r[1]==LABEL["pitch"])
            assert float(row[6])==4 and float(row[9])==2 and row[5]
        finally:
            d.close()
            w.close()
            app.processEvents()


def test_pad_only_cut_and_duplicate_target():
    b=board()
    b.layers[0].flashes.append(pad(10,role="SMDPAD"))
    b.layers[1].flashes.append(pad(10,3))
    b.layers.append(Layer("paste","顶层钢网",flashes=[pad(10,1)]))
    r=rows(b,cuts=[dict(id="R",kind="route",line=[[8,0],[8,4]],width_mm=1)],
           points=[dict(id="A",side="top",xy=[2,2]),dict(id="B",side="top",xy=[2.1,2])])
    assert get(r,"cut")[0][2]==pytest.approx(.5)
    assert "焊盘候选" in get(r,"cut")[0][8]
    assert not get(r,"pitch")


def test_bad_angle_and_units(tmp_path):
    b,bom=mounted(tmp_path)
    b.components[0].body=("SMT",1,2,361)
    r=rows(b,bom,tools=[dict(ref="R1",side="top",polygon=rect(3,1,6,3))])
    assert get(r,"tool")[0][2] is None
    obj=data()
    obj["unit"]="inch"
    f=tmp_path/"units.json"
    f.write_text(json.dumps(obj))
    with pytest.raises(ValueError):
        dfm.load_rules(f)


def test_synthetic_import_example():
    from pathlib import Path
    config=dfm.load_rules(Path(__file__).resolve().parents[1]/"pcba-post.example.json")
    assert get(dfm.analyze(board(),config),"pitch")[0][2]==4
