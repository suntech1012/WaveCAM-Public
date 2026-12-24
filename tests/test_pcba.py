"""Synthetic assembly evidence, including the actual local review dialog."""
import csv
import random
from dataclasses import replace
from unittest.mock import patch

import pytest
from clearcam import dfm
from clearcam.centroid import parse_centroid_text
from clearcam.copper import _shape
from clearcam.dfm_bom import read_bom
from clearcam.dfm_pcba import PCBA, minimum
from clearcam.gerber import GerberParser
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point, Region


def pad(x,w=1,y=2,role="",pol="D",angle=0,h=None):
    ap=Aperture(10,"R" if h else "C",w,h,rotation=angle,pad_function=role)
    return Flash(Point(x,y),ap,pol)


def sample():
    pts = [Point(x,y) for x,y in [(0,0),(12,0),(12,10),(4,10),(4,4),(0,4),(0,0)]]
    profile=Layer("edge","板框",draws=[Draw(a,b,Aperture(10,"C",.01)) for a,b in zip(pts,pts[1:])])
    top=Layer("T","顶层线路",copper_level=1,flashes=[
        pad(2,2,role="SMDPAD",angle=90,h=1),
        pad(6,2,role="COMPONENTPAD"),pad(9,2,role="COMPONENTPAD")])
    return Board(layers=[top,Layer("B","底层线路",copper_level=2),
        Layer("D","钻孔",drill_depth="through",drill_plated=True,drill_span=(1,2),
              flashes=[pad(6),pad(9)]),
        Layer("P","顶层钢网",flashes=[pad(2,.8)]),
        Layer("M","顶层阻焊",file_polarity="negative",flashes=[pad(x,2.4) for x in (2,6,9)]),
        profile])


def run(board, bom=None):
    return [r for r in dfm.analyze(board,dfm.load_rules(),bom=bom) if r[9]=="PCBA 本地"]


def find(rows,key):
    return [r for r in rows if r[1]==PCBA[key]]


def test_physical_edges_not_centres():
    rows=run(sample())
    for key,value in dict(smt_edge=1,mixed_pad=2.5,dip_gap=1,hole_paste=3.1,wave_gap=1).items():
        row=find(rows,key)[0]
        assert row[2]==pytest.approx(value) and row[3] is None and row[0]=="未配置"
        assert row[5] is not None and row[8]
    assert not find(rows,"body_edge")


def test_x2_attributes_reset():
    l=GerberParser().parse("%FSLAX36Y36*%%MOMM*%%TA.AperFunction,ComponentPad*%"
        "%ADD10C,2*%%TD*%%ADD11C,1*%D10*X0Y0D03*D11*X3000000Y0D03*M02*","x.gtl")
    assert [p.aperture.pad_function for p in l.flashes]==["COMPONENTPAD",""]


@pytest.mark.parametrize("change",["npth","unknown","via","via_drill","blind","span","unmarked"])
def test_not_a_dip(change):
    board=sample()
    top,_,d=board.layers[:3]
    if change=="npth": d.drill_plated=False
    if change=="unknown": d.drill_plated=None
    if change=="blind": d.drill_depth="blind"
    if change=="span": d.drill_span=(1,4)
    if change=="via_drill": d.flashes=[pad(x,role="VIADRILL") for x in (6,9)]
    if change in ("via","unmarked"):
        top.flashes[1:]=[pad(x,2,role="VIAPAD" if change=="via" else "") for x in (6,9)]
    rows=run(board)
    assert not find(rows,"mixed_pad") and not find(rows,"dip_gap")


def test_clear_repaint_and_cross_face():
    b=sample()
    top=b.layers[0]
    top.flashes.append(pad(2,3,pol="C"))
    assert not find(run(b),"smt_edge")
    top.flashes.append(top.flashes[0])
    assert find(run(b),"smt_edge")[0][2]==pytest.approx(1)
    b.layers[3].kind="底层钢网"
    assert not find(run(b),"mixed_pad")


def test_fill_not_pad_and_missing_mask():
    b=sample()
    b.layers[0].flashes.pop(0)
    b.layers[0].regions=[Region(((Point(0,0),Point(4,0),Point(4,4),Point(0,4),Point(0,0)),))]
    assert not find(run(b),"smt_edge")
    b=sample()
    b.layers.pop(4)
    b.layers[0].flashes[0]=pad(2,4,h=4)
    assert not find(run(b),"smt_edge")
    assert all(r[2] is None for r in find(run(b),"wave_gap"))


def test_concavity_and_threshold():
    b=sample()
    b.layers[0].flashes[0]=pad(5,1,7,role="SMDPAD")
    b.layers[3].flashes=[pad(5,.8,7)]
    b.layers[4].flashes[0]=pad(5,1.2,7)
    data=dict(source="synthetic",version="v",rules=dict(smt_edge=dict(enabled=True,min_mm=.6,clause="A")))
    r,=dfm.analyze(b,data)
    assert r[2:4]==(.5,.6) and r[0]=="风险候选"


def test_index_vs_brute_force():
    rng=random.Random(33)
    def items(n):
        return [(_shape(pad(rng.uniform(0,100),rng.uniform(.1,2),rng.uniform(0,100),
                            angle=rng.uniform(0,180),h=1 if i%2 else None)),str(i)) for i in range(n)]
    a,b=items(80),items(90)
    for right in (None,b):
        ref=min(max(0.,f.core.distance(g.core)-f.radius-g.radius)
                for i,(f,_) in enumerate(a) for j,(g,_) in enumerate(right or a)
                if right or i!=j)
        assert minimum(a,right)[0]==pytest.approx(ref)


HEADER="Designator,CenterXmm,CenterYmm,MountType,BodyWidthMM,BodyHeightMM,BoardCCWDeg,Side"
COORDS=HEADER+"\nR1,2,2,SMT,2,1,90,Top\nR2,4,2,SMT,1,1,0,Top\nJ1,7,2,DIP,2,1,0,Top"


def bom_file(tmp_path):
    p=tmp_path/"synthetic.csv"
    p.write_text("Ref,DNP\nR1,no\nR2,no\nJ1,no\nC1,yes\nU1,no\n",encoding="utf8")
    return p


def test_bodies_dnp_duplicates_missing(tmp_path):
    board=sample()
    board.components=parse_centroid_text(COORDS+"\nC1,3,2,SMT,1,1,0,Top\nX1,3,2,SMT,1,1,0,Top")
    bom=read_bom(bom_file(tmp_path))
    rows=run(board,bom)
    for k,v in dict(smt_body=1,mixed_body=1.5,body_edge=1).items():
        assert find(rows,k)[0][2]==pytest.approx(v)
    text=str(find(rows,"placement"))
    assert all(x in text for x in ("DNP","U1","X1"))
    board.components.append(board.components[0])
    assert not find(run(board,bom),"smt_body")
    assert not find(run(board),"body_edge")


def test_unknown_rotation_and_bottom(tmp_path):
    b=sample()
    bom=read_bom(bom_file(tmp_path))
    b.components=parse_centroid_text(COORDS.replace("BoardCCWDeg","Rotation"))
    assert not find(run(b,bom),"body_edge")
    b.components=parse_centroid_text(COORDS.replace("90,Top","90,Bottom"))
    assert not find(run(b,bom),"smt_body")


def test_start_bom_and_unified_csv(tmp_path):
    from PySide6.QtWidgets import QApplication,QTableWidget,QPushButton,QCheckBox
    from clearcam import main_window,dfm_ui
    app=QApplication.instance() or QApplication([])
    with patch.object(main_window,"_settings") as settings, patch.object(dfm_ui,"default_catalog",return_value=tmp_path/"absent"):
        settings.return_value.value.side_effect=lambda key,default,**kw:default
        w=main_window.MainWindow()
        board=sample()
        board.components=parse_centroid_text(COORDS)
        w.set_board(board)
        w.show()
        dfm_ui.show_dfm(w)
        app.processEvents()
        d=app.activeModalWidget()
        try:
            d.findChild(QCheckBox,"dfmBatchEnabled").setChecked(False)
            d.findChild(QPushButton,"dfmStart").click()
            t=d.findChild(QTableWidget,"dfmUnifiedResults")
            def names():
                return [t.item(i,1).text() for i in range(t.rowCount())]
            assert PCBA["mixed_pad"] in names()
            with patch.object(dfm_ui.QFileDialog,"getOpenFileName",return_value=(str(bom_file(tmp_path)),"")):
                next(x for x in d.findChildren(QPushButton) if x.text().startswith("导入 BOM")).click()
            assert PCBA["mixed_body"] in names()
            path=tmp_path/"review.csv"
            with patch.object(dfm_ui.QFileDialog,"getSaveFileName",return_value=(str(path),"")):
                d.findChild(QPushButton,"dfmExport").click()
            with path.open(encoding="utf-8-sig",newline="") as f:
                row=next(r for r in csv.reader(f) if r[1]==PCBA["mixed_body"])
            assert float(row[6])==1.5 and row[9] and row[10] and row[5]
            next(x for x in d.findChildren(QPushButton) if x.text()=="移除 BOM").click()
            assert PCBA["mixed_body"] not in names()
        finally:
            d.close()
            w.close()
            app.processEvents()


def test_wave_side_and_direction_import(tmp_path):
    import json
    data=dfm.load_rules()
    data.update(source="synthetic",version="test")
    rule=dict(enabled=True,min_mm=1.2,clause="test",solder_side="top",travel_deg=90)
    data["rules"]["wave_gap"]=rule
    path=tmp_path/"wave.json"
    path.write_text(json.dumps(data))
    rows=find(dfm.analyze(sample(),dfm.load_rules(path)),"wave_gap")
    assert rows[0][:4]==("风险候选",PCBA["wave_gap"],1,1.2)
    assert "横向 3.000 mm" in rows[0][8] and "沿过板方向 0.000 mm" in rows[0][8]
    rule["solder_side"]="bottom"
    assert not any(r[2] is not None for r in find(dfm.analyze(sample(),data),"wave_gap"))
    rule["travel_deg"]=360
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        dfm.load_rules(path)
