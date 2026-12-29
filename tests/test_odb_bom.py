from io import BytesIO

import pytest

from clearcam.model import Board, Component
from clearcam.odb_bom import parse_bom, associate_embedded_bom, evidence_rows
from clearcam.odb_io import Job


def bom(*refs):
    return ("RD_CPN\n"+"\n".join(refs)+"\nRD_CPN_END\nCPN_MPN\n"+
            "CPN A\nMPN MX\nVND Maker\nQLF 0\nCHS 1\n"+
            "CPN A\nMPN MY\nVND Maker2\nQLF 1\nCHS 0\nCPN_MPN_END\n"+
            "CP\nCPN A\nIPN I1\nPKG CAD1\nCP_END\n").encode("utf8")


def test_bom_does_not_follow_line_file_link():
    records,alts,parts=parse_bom(bom("REF R1\nCPN A\nNO_POP 0\nLNFILE 1 ../../private"))
    assert records==[dict(ref="R1",cpn="A",no_pop="0")]
    assert len(alts)==2 and alts[0]["qualification"]=="0" and alts[1]["qualification"]=="1"
    assert parts[0]["ipn"]=="I1"


def test_active_bom_exact_refs_cpn_and_part_id_are_separate():
    b=Board(components=[Component("R1",1,2,part_number="Different"),Component("R2",2,3)])
    notes=set()
    associate_embedded_bom(b,{"steps/a/stephdr":b"AFFECTING_BOM=BOM\n",
        "steps/a/boms/bom/bom":bom("REF R1\nCPN A\nNO_POP 0","REF R3\nCPN B\nNO_POP 0")},
        "steps/a/",notes)
    r=b.reported_bom
    assert r["status"]=="active" and r["source_records"]==2 and len(r["matched"])==1
    assert r["matched"][0]["component_part_id"]=="Different"
    assert r["unmatched"][0]["ref"]=="R3" and r["missing_component_refs"]==["R2"]
    assert r["cpn_with_qualified_alternate_count"]==1 and not r["conflicting_population"]
    assert all(c.body is None for c in b.components)
    assert any(row[0]=="待复核" for row in evidence_rows(r))


def test_candidate_bom_and_unqualified_material_remain_review_evidence():
    b=Board(components=[Component("R1",0,0)])
    payload=b"RD_CPN\nREF R1\nCPN B\nRD_CPN_END\n"
    associate_embedded_bom(b,{"a/boms/x/bom":payload},"a/",set())
    r=b.reported_bom
    assert r["status"]=="candidate" and r["cpn_with_qualified_alternate_count"]==0
    assert any(row[0]=="待补证据" for row in evidence_rows(r))


def test_multiple_boms_without_active_choice_is_ambiguous():
    b=Board();n=set()
    associate_embedded_bom(b,{"a/boms/x/bom":bom(),"a/boms/y/bom":bom()},"a/",n)
    assert b.reported_bom["status"]=="ambiguous"


def test_duplicate_refs_and_conflicting_no_pop_not_auto_accepted():
    b=Board(components=[Component("R1",0,0),Component("R2",0,0,do_not_populate=True)])
    associate_embedded_bom(b,{"a/stephdr":b"AFFECTING_BOM=BOM\n","a/boms/bom/bom":
        bom("REF R1\nCPN A","REF r1\nCPN A","REF R2\nCPN A\nNO_POP 0")},"a/",set())
    r=b.reported_bom
    assert len(r["ambiguous"])==2 and r["conflicting_population"]==["R2"]
    assert r["missing_component_refs"]==["R1"]


def test_no_implicit_case_or_item_matching():
    b=Board(components=[Component("R1",0,0)])
    associate_embedded_bom(b,{"a/boms/bom/bom":bom("REF r1\nCPN A")},"a/",set())
    assert not b.reported_bom["matched"]


def test_section_without_end_rejected():
    with pytest.raises(ValueError):parse_bom(b"RD_CPN\nREF R1\nCPN A")


def test_bounded_reader_retains_bom_only_canonical_section():
    j=Job()
    j.add("p/steps/a/boms/bom/bom",False,3,lambda:BytesIO(b"abc"))
    j.add("p/steps/a/bom",False,3,lambda:BytesIO(b"abc"))
    assert j.files["p/steps/a/boms/bom/bom"]==b"abc" and j.files["p/steps/a/bom"] is None
