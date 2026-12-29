import pytest
from clearcam.model import Board,Layer,Draw,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_silk_mask import confirmed_thin_silk

def board(width=.08,length=1.):
    return Board(layers=[Layer("legend","顶层丝印",file_function=("legend","top"),
        file_polarity="positive",draws=[Draw(Point(0,0),Point(length,0),Aperture(1,"C",width))])])

def test_isolated_thin_stroke_is_definite_nominal_violation():
    r=confirmed_thin_silk(Snapshot(board()),.1)
    assert r.status=="规则判定不符合" and "0.080" in r.measured

def test_overlapping_thicker_stroke_not_hard_violation():
    b=board()
    b.layers[0].draws.append(Draw(Point(0,0),Point(1,0),Aperture(2,"C",.2)))
    assert confirmed_thin_silk(Snapshot(b),.1) is None

def test_adjacent_join_does_not_preclude_independent_isolated_witness():
    b=board()
    b.layers[0].draws.append(Draw(Point(0,0),Point(0,1),Aperture(2,"C",.2)))
    assert confirmed_thin_silk(Snapshot(b),.1).status=="规则判定不符合"

@pytest.mark.parametrize("case",["width","length","missing_role","negative","warning","invalid_limit"])
def test_no_false_nominal_violation(case):
    b=board();threshold=.1
    if case=="width":b=board(.1)
    elif case=="length":b=board(length=.08)
    elif case=="missing_role":b.layers[0].file_function=()
    elif case=="negative":b.layers[0].file_polarity="negative"
    elif case=="warning":b.layers[0].negative=True
    else:threshold=0
    assert confirmed_thin_silk(Snapshot(b),threshold) is None

def test_duplicate_identical_source_stroke_counted_once():
    b=board();b.layers[0].draws.append(b.layers[0].draws[0])
    r=confirmed_thin_silk(Snapshot(b),.1)
    assert "1 条" in r.measured
