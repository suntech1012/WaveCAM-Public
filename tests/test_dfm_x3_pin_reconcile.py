import pytest
from clearcam.model import Board, Layer, Flash, Point, Aperture, Component
from clearcam.dfm_x3_pins import audit_x3_pins,evidence_rows
from clearcam.gerber_macro import positive_macro
from clearcam.copper import _shape


def pin(x=0.,y=0.,ref="U1",number="1",role="COMPONENTPIN",pol="D",dia=.1):
    return Flash(Point(x,y),Aperture(10,"C",dia,pad_function=role),pol,ref,number)


def board(source,copper,side="top",components=True):
    prefix="顶层" if side=="top" else "底层"
    b=Board(layers=[Layer("component","其他",flashes=source,file_function=("component","l1","top" if side=="top" else "bot"),file_polarity="positive"),
                    Layer("copper",prefix+"线路",flashes=copper,file_polarity="positive")])
    if components:b.components=[Component("U1",0.,0.,side=side,placement_source="gerber-x3:component")]
    return b


def test_exact_identity_and_copper_containment_not_acceptance():
    b=board([pin()],[pin(role="SMDPAD",dia=1.)])
    d,=audit_x3_pins(b)
    assert d['identity_matched']==d['center_equal']==d['copper_confirmed']==1
    assert evidence_rows(b)[0][0]=="资料补充"


def test_intentional_offset_valid_without_center_equality():
    d,=audit_x3_pins(board([pin(x=.1)],[pin(role="SMDPAD",dia=1.)]))
    assert d['copper_confirmed']==1 and d['center_equal']==0


def test_offset_outside_is_risk_candidate_not_failure():
    b=board([pin(x=2.)],[pin(role="SMDPAD",dia=1.)]);d,=audit_x3_pins(b)
    assert d['outside_candidate']==1 and evidence_rows(b)[0][0]=="风险候选"


def test_no_fuzzy_ref_matching_or_wrong_layer():
    d,=audit_x3_pins(board([pin(ref="U1")],[pin(ref="u1",role="SMDPAD")]))
    assert d['unmatched']==1 and not d['identity_matched']


def test_pin_without_adopted_component_is_not_evidence():
    d,=audit_x3_pins(board([pin()],[pin(role="SMDPAD")],components=False))
    assert d['invalid']==1 and not d['identity_matched']


def test_same_pin_distinct_physical_pads_proven_by_exact_bijection():
    b=board([pin(x=1.,number="MP"),pin(x=2.,number="MP")],
            [pin(x=2.,number="MP",role="CONNECTORPAD",dia=1.),pin(x=1.,number="MP",role="CONNECTORPAD",dia=1.)])
    d,=audit_x3_pins(b);assert d['identity_matched']==2 and d['copper_confirmed']==2 and not d['ambiguous']


def test_duplicate_identical_pad_ambiguous():
    d,=audit_x3_pins(board([pin()],[pin(role="SMDPAD"),pin(role="SMDPAD")]))
    assert d['ambiguous']==1 and not d['identity_matched']


def test_duplicate_source_cannot_reuse_same_copper_pad():
    d,=audit_x3_pins(board([pin(),pin()],[pin(role="SMDPAD")]))
    assert d['ambiguous']==2 and not d['identity_matched']


def test_clipped_copper_no_longer_contains_point():
    b=board([pin()],[pin(role="SMDPAD",dia=1.),pin(role="",pol="C",dia=2.)])
    d,=audit_x3_pins(b)
    assert d['identity_matched']==1 and not d['copper_confirmed'] and d['copper_unconfirmed']==1


def test_untrusted_copper_keeps_source_match_unconfirmed():
    b=board([pin()],[pin(role="SMDPAD")]); b.layers[1].warnings.append("解析警告")
    d,=audit_x3_pins(b)
    assert d['identity_matched']==1 and not d['copper_valid'] and not d['copper_confirmed']


def test_redundant_exact_macro_closing_vertex_preserves_shape():
    a=positive_macro(10,"M","M*4,1,5,0,0,1,0,1,1,0,1,0,0,0,0,0*",(),1.)
    assert a is not None
    g=_shape(Flash(Point(0,0),a)).surface()
    assert g.area==pytest.approx(1.)


def test_nonconsecutive_repeated_macro_vertex_is_not_repaired():
    a=positive_macro(10,"M","M*4,1,5,0,0,1,0,1,1,1,0,0,1,0,0,0*",(),1.)
    assert a is None
