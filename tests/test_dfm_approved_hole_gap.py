import pytest
from clearcam.dfm import analyze,load_rules
from clearcam.dfm_hole_limit import approved_hole_gap_rows
from clearcam.model import Board,Layer,Flash,Point,Aperture

def board(coords=((0,0),(.853492,0),(2,3))):
    ap=Aperture(4,"C",.6)
    d=Layer("drill","钻孔",drill_depth="through",drill_span=(1,2),drill_plated=True,flashes=[Flash(Point(x,y),ap) for x,y in coords])
    return Board(layers=[d])

def info(v,**extra):return dict(min_mm=v,source="SYNTHETIC v1",confirmed=True,all_pairs=True,**extra)

@pytest.mark.parametrize("v,state",[(.25,"规则判定符合"),(.3,"规则判定不符合"),(.253492,"待复核")])
def test_approved_true_minimum(v,state):
    row,=approved_hole_gap_rows(board(),info(v),"Class 2")
    assert row[0]==state and row[2]==pytest.approx(.253492) and row[3]==v

def test_unknown_inputs_fail_closed():
    req=info(.25);req["confirmed"]=False
    assert approved_hole_gap_rows(board(),req,"Class 2")[0][0]=="待复核"
    req=info(.25);req["all_pairs"]=False
    assert approved_hole_gap_rows(board(),req,"Class 2")[0][0]=="待复核"
    b=board();b.layers[0].drill_depth="unknown"
    assert approved_hole_gap_rows(b,info(.25),"Class 2")[0][0]=="待复核"

def test_not_x_neighbor_and_same_rule_identity():
    b=board(((0,0),(.5,10),(.853492,0)))
    r=[row for row in analyze(b,load_rules(),approved_hole_gap=info(.25)) if row[1]=="孔间净距"]
    assert len(r)==1 and r[0][0]=="规则判定符合" and r[0][2]==pytest.approx(.253492)
    baseline=[row for row in analyze(b,load_rules()) if row[1]=="孔间净距"]
    assert baseline and all(row[0]!="规则判定符合" for row in baseline)

def test_overlap_or_duplicate_cannot_pass():
    assert approved_hole_gap_rows(board(((0,0),(.1,0))),info(.25),"Class 2")[0][0]=="待复核"
