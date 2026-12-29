import pytest
from clearcam.model import Board,Layer,Flash,Point,Aperture,Region,Draw
from clearcam.dfm_copper_gap_limit import rows,inspect,face_gap
from clearcam.dfm import analyze,load_rules

def layer(side):
    kind="顶层线路" if side=="top" else "底层线路"
    return Layer(side,kind,file_function=("copper","l1" if side=="top" else "l2",side),file_polarity="positive")
def board(gap=.6):
    a=Aperture(1,"C",1);ls=[layer(s) for s in ("top","bottom")]
    for l in ls:l.flashes=[Flash(Point(0,0),a),Flash(Point(1+gap,0),a)]
    return Board(layers=ls)
def approved(v=.2,complete=True):return dict(min_mm=v,source="synthetic board approved geometric criterion",confirmed=True,all_layers=complete)
def rect(x,y,u,v,pol="D"):
    return Region((tuple(Point(a,b) for a,b in ((x,y),(u,y),(u,v),(x,v),(x,y))),),pol)
def test_reference_pass_only_and_approved_status():
    b=board()
    ref=rows(b,"Class 2")[0]
    assert ref[0]=="已实测·待补证据" and "参考预检：符合" in ref[8]
    assert rows(b,"Class 2",approved())[0][0]=="规则判定符合"
    assert rows(b,"Class 2",approved(.8))[0][0]=="规则判定不符合"
    assert rows(b,"Class 2",approved(.6))[0][0]=="待复核"
    assert rows(b,"Class 2",approved(complete=False))[0][0]=="待复核"
def test_exact_clear_split_proved():
    l=layer("top");l.regions=[rect(0,0,4,1),rect(1.5,-.5,2.5,1.5,"C")]
    g=face_gap(l)
    assert g.groups==2 and abs(g.nominal-1)<1e-9
def test_later_repaint_restores_connected_island():
    l=layer("top");l.regions=[rect(0,0,4,1),rect(1.5,-.5,2.5,1.5,"C"),rect(1.4,.2,2.6,.8)]
    g=face_gap(l)
    assert g.groups==1 and g.nominal is None
def test_circular_clipping_not_auto_pass():
    l=layer("top");l.flashes=[Flash(Point(0,0),Aperture(1,"C",2))]
    l.regions=[rect(-.5,-1.2,.5,1.2,"C")]
    l.native_paint_order=bytes([1,2])
    with pytest.raises(ValueError):face_gap(l)
def test_tangent_or_missing_layer_never_pass():
    b=board(0)
    assert rows(b,"Class 2",approved())[0][0]=="待复核"
    b=board();b.layers.pop()
    assert rows(b,"Class 2",approved())[0][0]=="待复核"
def test_same_original_dfm_rule_single_record():
    a=[r for r in analyze(board(),load_rules(),approved_copper_gap=approved()) if r[1]=="同层铜净距"]
    assert len(a)==1 and a[0][0]=="规则判定符合"
