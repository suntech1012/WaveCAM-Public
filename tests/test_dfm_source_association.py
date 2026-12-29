import pytest
from clearcam.model import Board, Layer, Flash, Point, Aperture
from clearcam.dfm_source_association import audit_sources,read_native_placement,evidence_rows
from clearcam.dfm_bom import read_bom

BOM="Reference,Qty,LCSC\nR1,1,C123\nR2,1,C999\n"
CPL="Ref,Val,Package,PosX,PosY,Rot,Side\nR1,10k,R0402,10,-10,-90,top\nR2,1k,R0402,20,-10,90,top\n"


def fixture(tmp_path,bom=BOM,cpl=CPL):
    b=tmp_path/"bom.csv";b.write_text(bom,encoding="utf8")
    c=tmp_path/"placement.csv";c.write_text(cpl,encoding="utf8")
    ap=Aperture(10,"C",2,pad_function="SMDPAD")
    layer=Layer("top","顶层线路",flashes=[Flash(Point(10,-10),ap,component_ref="R1",pin_number="1"),
                                          Flash(Point(20,-10),ap,component_ref="R2",pin_number="1")])
    return Board(layers=[layer]),b,c


def test_native_kicad_and_sku_exact(tmp_path):
    board,b,c=fixture(tmp_path)
    r=audit_sources(board,b,c,unit="mm",confirmed=True)
    assert r["counts"]=={"pad_envelope_agrees":2}
    assert r["matched_refs"]==2 and r["lcsc_sku_count"]==2
    assert r["records"][0]["rotation_raw"]==-90 and r["records"][0]["y_mm"]==-10
    assert r["records"][0]["source_row"]==2
    assert r["records"][0]["lcsc_sku"]=="C123"
    assert not read_bom(b).materials
    assert not board.components
    assert evidence_rows(r)[0][0]=="资料补充"


def test_jlc_native_schema_and_explicit_mils(tmp_path):
    _,_,c=fixture(tmp_path,cpl="Designator,Mid X,Mid Y,Rotation,Layer\nR1,100mil,-200mil,90,Bottom\n")
    r=read_native_placement(c,"mil")
    assert r[0]["x_mm"]==pytest.approx(2.54) and r[0]["y_mm"]==pytest.approx(-5.08)
    assert r[0]["side"]=="bottom"


@pytest.mark.parametrize("cpl,unit",[
 ("Ref,X mm,Y mm,Rotation,Side\nR1,1,2,0,top\n","mil"),
 ("Ref,X mm,X mm,Y mm,Rotation,Side\nR1,1,1,2,0,top\n","mm"),
 (CPL,""),
])
def test_unit_conflicts_and_duplicate_columns(tmp_path,cpl,unit):
    _,_,p=fixture(tmp_path,cpl=cpl)
    with pytest.raises(ValueError):read_native_placement(p,unit)


def test_no_guess_unit_or_side(tmp_path):
    _,_,c=fixture(tmp_path,cpl="Designator,Mid X,Mid Y,Rotation,Layer\nR1,10mil,20mm,0,top\nR2,10,20,0,Bogus\n")
    r=read_native_placement(c,"mm")
    assert all("issue" in x for x in r)


def test_ambiguities_and_offsets_not_pass(tmp_path):
    board,b,c=fixture(tmp_path,cpl=CPL+"R1,10k,other,10,-10,0,top\nR3,1k,other,10,-10,0,top\n")
    r=audit_sources(board,b,c,unit="mm",confirmed=True)
    assert r["counts"]=={"duplicate_placement_ref":2,"pad_envelope_agrees":1,"placement_only":1}
    assert r["matched_refs"]==1 and r["placement_only"]==["R3"]


def test_duplicate_bom_one_row_not_unique(tmp_path):
    board,b,c=fixture(tmp_path,bom='Reference,Qty,LCSC\n"R1,R1",1,C123\nR2,1,C999\n')
    r=audit_sources(board,b,c,unit="mm",confirmed=True)
    assert r["counts"]["ambiguous_bom"]==1 and r["matched_refs"]==1 and r["lcsc_sku_count"]==1


def test_repeated_bom_across_rows(tmp_path):
    board,b,c=fixture(tmp_path,bom=BOM+"R1,1,C456\n")
    r=audit_sources(board,b,c,unit="mm",confirmed=True)
    assert r["counts"]["ambiguous_bom"]==1


def test_revision_not_confirmed_identity_only(tmp_path):
    board,b,c=fixture(tmp_path)
    r=audit_sources(board,b,c,unit="mm",confirmed=False)
    assert r["counts"]=={"unconfirmed_revision_origin":2} and r["matched_refs"]==2


def test_preview_only_does_not_confirm_geometry(tmp_path):
    board,b,c=fixture(tmp_path);board.preview_only_reason="preview"
    assert audit_sources(board,b,c,unit="mm",confirmed=True)["counts"]=={"board_preview_only":2}


def test_no_automatic_translation_or_mirror(tmp_path):
    board,b,c=fixture(tmp_path,cpl=CPL.replace("10,-10,-90","10,10,-90"))
    r=audit_sources(board,b,c,unit="mm",confirmed=True)
    assert r["counts"]["outside_board_bounds"]==1


def test_candidate_nominal_envelope_not_body_or_test(tmp_path):
    board,b,c=fixture(tmp_path,cpl=CPL.replace("10,-10,-90","12,-10,-90"))
    r=audit_sources(board,b,c,unit="mm",confirmed=True)
    assert r["counts"]["outside_nominal_pad_envelope"]==1
    assert r["records"][0]["nominal_envelope_distance_mm"]>0
    assert evidence_rows(r)[1][0]=="待补证据"


def test_no_hidden_pad_role_inference(tmp_path):
    board,b,c=fixture(tmp_path)
    board.layers[0].flashes[0]=Flash(Point(10,-10),Aperture(10,"C",2),component_ref="R1",pin_number="1")
    assert audit_sources(board,b,c,unit="mm",confirmed=True)["counts"]["no_same_side_attributed_pad"]==1


def test_bom_dnp_does_not_become_fitted(tmp_path):
    board,b,c=fixture(tmp_path,bom="Reference,Qty,LCSC,DNP\nR1,1,C123,yes\nR2,1,C999,no\n")
    r=audit_sources(board,b,c,unit="mm",confirmed=True)
    assert r["counts"]["explicit_dnp_in_placement"]==1


def test_blank_rows_keep_source_line_number(tmp_path):
    _,_,c=fixture(tmp_path,cpl=CPL.replace("R2,","\nR2,"))
    r=read_native_placement(c,"mm")
    assert r[1]["source_row"]==4
