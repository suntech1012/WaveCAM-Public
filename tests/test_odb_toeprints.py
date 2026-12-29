from clearcam.model import Board, Component
from clearcam.odb_components import associate_odb_placements
from clearcam.odb_toeprints import associate_odb_toeprints, evidence_rows
import pytest


def data(*lines):
    return ("\n".join(lines)+"\n").encode("ascii")


BASE="steps/a/"
TOP=BASE+"layers/comp_+_top/components"
BOT=BASE+"layers/comp_+_bot/components"
EDA=BASE+"eda/data"
FLAGS=dict(TYPE="COMPONENT",CONTEXT="BOARD",POLARITY="POSITIVE")
LAYERS=[(1,("comp_+_top",FLAGS)),(2,("comp_+_bot",FLAGS))]
C="CMP 0 2 3 0 N R1 PART"
# pin index 1 occurs before pin index 0; SNT TOP uses physical ordinal 0,1.
A="TOP 1 2.1 3 90 N 1 1 2"
B="TOP 0 1.9 3 0 N 1 2 1"
P="PKG RC 0.1 -1 -1 1 1"
PIN1="PIN 1 S 0 0 0 U U"
PIN2="PIN 2 S 0 0 0 U U"
NETS=("NET $NONE$","NET GND","SNT VIA","SNT TOP T 0 0","SNT TOP T 0 1")


def obtain(top=(C,A,B), eda=NETS+(P,PIN1,PIN2), bottom=(),unit="UNITS=MM"):
    files={TOP:data(unit,*top),BOT:data("UNITS=MM",*bottom)}
    if eda is not None:files[EDA]=data("UNITS=MM",*eda)
    board=Board(preview_only_reason="unsupported physical geometry")
    notes=set()
    associate_odb_placements(board,files,BASE,LAYERS,notes)
    associate_odb_toeprints(board,files,BASE,LAYERS,notes)
    assert board.preview_only_reason
    return board.reported_odb_pins


def test_ordinal_not_pin_index_and_subnet_includes_via():
    r=obtain()
    assert not r["issues"] and len(r["matched"])==2
    assert [(p["toeprint_ordinal"],p["pin_index"],p["net_name"]) for p in r["matched"]]==[(0,1,"GND"),(1,0,"GND")]
    assert r["matched"][0]["rotation"]==270 and r["matched"][0]["x_mm"]==2.1
    assert all(row[0]=="资料补充" for row in evidence_rows(r))


def test_explicit_inch_units_and_rotation_mirror():
    r=obtain(top=(C,A.replace("90 N","90 M"),B),unit="UNITS=INCH")
    assert r["matched"][0]["x_mm"]==pytest.approx(2.1*25.4)
    assert r["matched"][0]["mirrored"] is True


@pytest.mark.parametrize("eda,issue",[
    (NETS+(P,PIN2,PIN1),"package_pin_mismatch"),
    (NETS+(P,PIN1),"package_pin_mismatch"),
    (NETS+("PKG",PIN1,PIN2),"package_pin_mismatch"),
    (("NET $NONE$","NET GND","SNT TOP T 0 0","SNT TOP T 0 1")+(P,PIN1,PIN2),"missing_duplicate_or_conflicting_snt_link"),
    (NETS+("SNT TOP T 0 0",P,PIN1,PIN2),"missing_duplicate_or_conflicting_snt_link"),
    (None,"missing_eda"),
])
def test_fail_closed(eda,issue):
    r=obtain(eda=eda)
    assert r["issues"][issue]>=1 and len(r["matched"])<2
    assert any(row[0]=="待补证据" for row in evidence_rows(r))


def test_malformed_top_keeps_ordinal():
    r=obtain(top=(C,"TOP broken",B))
    assert r["unresolved"][0]["toeprint_ordinal"]==0
    assert r["matched"][0]["toeprint_ordinal"]==1
    assert r["matched"][0]["pin_index"]==0


def test_malformed_pin_keeps_index():
    r=obtain(eda=NETS+(P,"PIN",PIN2))
    assert r["matched"][0]["pin_name"]=="2"
    assert r["unresolved"][0]["pin_name"]=="1"


def test_duplicate_pin_index_is_not_adopted():
    r=obtain(top=(C,A,A))
    assert not r["matched"] and r["issues"]["duplicate_pin_index"]==2


def test_duplicate_reference_across_sides_not_adopted():
    r=obtain(bottom=(C,A))
    assert not r["matched"] and r["issues"]["unadopted_component"]==3


def test_extra_link_and_bad_unit_are_detected():
    r=obtain(eda=NETS+("SNT TOP B 10 10",P,PIN1,PIN2))
    assert r["issues"]["extra_snt_links"]==1
    r=obtain(unit="UNITS=UM")
    assert not r["matched"] and r["issues"]["invalid_component_units"]==1


def test_selected_step_only():
    files={TOP:data("UNITS=MM",C,A,B),BOT:data("UNITS=MM"),EDA:data("UNITS=MM",*NETS,P,PIN1,PIN2),
           "steps/other/layers/comp_+_top/components":data("UNITS=MM",C,A,B)}
    b=Board(); notes=set()
    associate_odb_placements(b,files,BASE,LAYERS,notes)
    associate_odb_toeprints(b,files,BASE,LAYERS,notes)
    assert b.reported_odb_pins["source_records"]==2
