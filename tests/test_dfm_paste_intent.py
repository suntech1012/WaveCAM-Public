from unittest.mock import patch
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_kicad_cad import _tree
from clearcam.dfm_paste_intent import intent_review
from clearcam.dfm_direct_geometry import PASS,FAIL,UNKNOWN

CAD='''(kicad_pcb
(footprint "Resistor:0603" (layer "F.Cu") (at 0 0)
(property "Reference" "R1") (attr smd)
(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask")))
(footprint "TestPoint:TestPoint_Pad" (layer "F.Cu") (at 5 0)
(property "Reference" "TP1") (attr smd)
(pad "1" smd circle (at 0 0) (size .6 .6) (layers "F.Cu" "F.Mask"))))'''
def fixture(*,needed=True,unwanted=False,mask=True,missing_role=False,empty=False):
    cu=[Flash(Point(0,0),Aperture(1,"R",1,1,pad_function="SMDPad"),component_ref="R1",pin_number="1"),
        Flash(Point(5,0),Aperture(2,"C",.6,pad_function="" if missing_role else "TestPad"),component_ref="TP1",pin_number="1")]
    ls=[Layer("Cu","顶层线路",file_function=("copper","l1","top"),file_polarity="positive",flashes=cu)]
    if mask:ls.append(Layer("mask","顶层阻焊",file_function=("soldermask","top"),file_polarity="negative",flashes=[Flash(Point(0,0),Aperture(3,"R",1.2,1.2)),Flash(Point(5,0),Aperture(4,"C",.8))]))
    pa=[]
    if needed:pa.append(Flash(Point(0,0),Aperture(5,"R",.8,.8)))
    if unwanted:pa.append(Flash(Point(5,0),Aperture(6,"C",.6)))
    if not empty and pa:ls.append(Layer("paste","顶层钢网",file_function=("paste","top"),file_polarity="positive",flashes=pa))
    b=Board(layers=ls,reported_job={"revision":"R1"})
    if empty:b.explicit_empty_paste["top"]="confirmed-empty"
    return b
def run(b,cad=CAD,ev=None):
    with patch("clearcam.dfm_paste_intent.bound_design",return_value=(_tree(cad),(0.,0.))):
        return intent_review(b,{"enabled":True},ev)
def test_known_paste_and_no_paste_match():
    assert [x.status for x in run(fixture())]==[PASS,PASS]
def test_omitted_and_extra_paste_detected():
    assert [x.status for x in run(fixture(needed=False,unwanted=True))]==[FAIL,FAIL]
def test_missing_mask_and_unknown_source_role():
    assert [x.status for x in run(fixture(mask=False,missing_role=True))]==[UNKNOWN,UNKNOWN]
def test_empty_shipping_stencil():
    assert [x.status for x in run(fixture(empty=True))]==[FAIL,PASS]
def test_no_actual_binding_or_conflicting_version():
    b=fixture()
    assert [x.status for x in intent_review(b)]==[UNKNOWN,UNKNOWN]
    assert [x.status for x in run(b,ev={"board_revision":"R2"})]==[UNKNOWN,UNKNOWN]
def test_dnp_excluded_not_guessed_actual_fitted():
    assert run(fixture(),CAD.replace('(property "Reference" "R1") (attr smd)','(property "Reference" "R1") (attr smd dnp)'))[0].status==UNKNOWN

def test_wrong_face_paste_blocks_positive_scope():
    bad=CAD.replace('"F.Cu" "F.Paste" "F.Mask"', '"F.Cu" "B.Paste" "F.Mask"')
    rows=run(fixture(),bad)
    assert rows[0].status==UNKNOWN
    assert rows[1].status==UNKNOWN
