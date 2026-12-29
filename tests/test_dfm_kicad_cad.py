import pytest
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_kicad_cad import audit_cad,_tree,evidence_rows

FP='''(footprint "R:demo" (layer "F.Cu") (at 15 15 90)
(property "Reference" "R1") (attr smd dnp exclude_from_bom)
(pad "1" smd rect (at 1 0) (layers "F.Cu" "F.Paste"))
(pad "2" smd rect (at -1 0) (layers "F.Cu" "F.Paste")))'''
H='''(footprint "Hole" (layer "F.Cu") (at 15 15)
(fp_text reference "H1") (pad "" np_thru_hole circle (at 0 0) (size 2 2) (drill 2) (layers "*.Cu" "*.Mask")))'''

def write(tmp_path,fp,setup="(setup (aux_axis_origin 5 5))"):
 p=tmp_path/"board.kicad_pcb"
 p.write_text("(kicad_pcb (version 20260206) "+setup+" "+fp+")",encoding="utf8")
 return p

def board():
 ap=Aperture(10,"C",1,pad_function="SMDPAD")
 return Board(layers=[Layer("top","顶层线路",flashes=[
  Flash(Point(10,-9),ap,component_ref="R1",pin_number="1"),
  Flash(Point(10,-11),ap,component_ref="R1",pin_number="2")]),
  Layer("drill","钻孔",flashes=[Flash(Point(10,-10),Aperture(11,"C",2))])])

def source(ref="R1",state="placement_only"):
 return dict(confirmed_scope=True,bom_only=[],records=[dict(ref=ref,side="top",state=state,x_mm=10,y_mm=-10)])

def run(tmp_path,fp=FP,src=None,b=None,origin="aux",confirmed=True):
 return audit_cad(b or board(),src or source(),write(tmp_path,fp),origin_mode=origin,confirmed=confirmed)

def test_dnp_and_exact_rotated_pad_centers(tmp_path):
 r=run(tmp_path)
 assert r["explained"]=={"cad_dnp_excluded_bom":1}
 assert r["records"][0]["copper_pad_centers_matched"]==2
 assert r["records"][0]["cad_offset_mm"]==0
 assert evidence_rows(r)[0][0]=="资料补充"

@pytest.mark.parametrize("fp",[FP.replace(" exclude_from_bom",""),FP.replace(" dnp",""),
 FP.replace('(pad "2" smd rect (at -1 0)','(pad "2" smd rect (at -2 0)')])
def test_no_false_dnp_explanation(tmp_path,fp):
 assert run(tmp_path,fp=fp)["explained"]=={}

def test_duplicate_even_malformed_rejected(tmp_path):
 r=run(tmp_path,fp=FP+FP.replace('(at 15 15 90)','(at bad 15 90)'))
 assert r["duplicate_refs"]==["R1"] and not r["explained"]

def test_native_legacy_ref_and_mechanical_nominal_drill(tmp_path):
 r=run(tmp_path,fp=H,src=source("H1","no_same_side_attributed_pad"))
 assert r["explained"]=={"cad_mechanical_hole_datum":1}
 assert r["records"][0]["nominal_drill_matches"]==1

@pytest.mark.parametrize("h",[H.replace("np_thru_hole","thru_hole"),H.replace("(drill 2)","(drill 3)"),
 H.replace("(drill 2)","(drill oval 2 2)"),
 H.replace('(layers "*.Cu" "*.Mask")','(layers "*.Cu" "*.Mask") (net 1 "GND")')])
def test_mechanical_not_guessed_from_name(tmp_path,h):
 assert run(tmp_path,fp=h,src=source("H1","no_same_side_attributed_pad"))["explained"]=={}

def test_datum_offset_explained(tmp_path):
 assert run(tmp_path,src=source("R1","outside_nominal_pad_envelope"))["explained"]=={"cad_datum_matches_copper":1}

def test_source_conflict_origin_and_preview(tmp_path):
 assert run(tmp_path,src=source("R1","duplicate_placement_ref"))["counts"]=={"source_conflict":1}
 assert run(tmp_path,origin="board")["counts"]=={"cad_anchor_mismatch":1}
 assert run(tmp_path,confirmed=False)["counts"]=={"unconfirmed_scope":1}
 b=board();b.preview_only_reason="preview only"
 assert run(tmp_path,b=b)["counts"]=={"unconfirmed_scope":1}

def test_unconfirmed_original_source(tmp_path):
 s=source();s["confirmed_scope"]=False
 assert run(tmp_path,src=s)["counts"]=={"unconfirmed_scope":1}

def test_explicit_aux_required(tmp_path):
 p=write(tmp_path,FP,setup="(setup)")
 with pytest.raises(ValueError):audit_cad(board(),source(),p,origin_mode="aux",confirmed=True)

def test_no_bottom_mirror_guess(tmp_path):
 s=source();s["records"][0]["side"]="bottom"
 assert not run(tmp_path,fp=FP.replace('"F.Cu"','"B.Cu"'),src=s)["explained"]

def test_bom_only_scope_not_fitted_assumption(tmp_path):
 s=source();s["bom_only"]=["R1"]
 r=run(tmp_path,fp=FP.replace("(attr smd dnp exclude_from_bom)","(attr smd exclude_from_pos_files)"),src=s)
 assert r["bom_only"]==[dict(ref="R1",reason="cad_excluded_from_pos")]

@pytest.mark.parametrize("text",["(a",")","(a) (b)",'(a "unclosed)',"("*100+"a"+")"*100])
def test_bad_or_unbounded_sexpressions(text):
 with pytest.raises(ValueError):_tree(text)

def test_quoted_parentheses_and_escape():
 assert _tree('(a "text (foo) \\"quote\\"")')==["a",'text (foo) "quote"']

def test_cad_hole_source_plating_agreement_and_conflict(tmp_path):
 b=board();b.layers[1].drill_plated=False
 r=run(tmp_path,fp=H,src=source("H1","no_same_side_attributed_pad"),b=b)
 assert r["records"][0]["source_npth_matches"]==1
 b.layers[1].drill_plated=True
 r=run(tmp_path,fp=H,src=source("H1","no_same_side_attributed_pad"),b=b)
 assert not r["explained"] and r["records"][0]["cad_drill_plating_conflict"] is True


def bottom_board():
    b=board()
    b.layers[0].kind="底层线路"
    return b

def test_bottom_coordinates_native_not_mirrored(tmp_path):
    fp=FP.replace('"F.Cu"','"B.Cu"')
    src=source();src["records"][0]["side"]="bottom"
    r=run(tmp_path,fp=fp,src=src,b=bottom_board())
    assert r["explained"]=={"cad_dnp_excluded_bom":1}
    m=r["design_pin_maps"][0]
    assert m["side"]=="bottom" and m["mount"]=="SMT" and m["dnp"]
    assert [p["xy"] for p in m["pins"]]==[[10,-9],[10,-11]]
    fp=fp.replace('(at 1 0)','(at -1 0)').replace('(at -1 0) (layers "B.Cu"','(at -1 0) (layers "B.Cu"')
    assert not run(tmp_path,fp=fp,src=src,b=bottom_board())["design_pin_maps"]

def test_exact_match_rejects_duplicate_flash(tmp_path):
    b=bottom_board();b.layers[0].flashes.append(b.layers[0].flashes[0])
    src=source();src["records"][0]["side"]="bottom"
    r=run(tmp_path,fp=FP.replace('"F.Cu"','"B.Cu"'),src=src,b=b)
    assert not r["design_pin_maps"]

def test_bom_only_same_side_map_not_fitted(tmp_path):
    src=dict(confirmed_scope=True,bom_only=["R1"],records=[])
    fp=FP.replace('dnp exclude_from_bom','exclude_from_pos_files')
    r=run(tmp_path,fp=fp,src=src)
    assert r["design_pin_maps"][0]["origin"].startswith("BOM+")
    assert r["design_pin_maps"][0]["mount"]=="SMT"
    assert r["scope"]=="design_intent_and_coordinate_only"
    assert not run(tmp_path,fp=fp,src=src,confirmed=False)["design_pin_maps"]
    src["bom_duplicate_refs"]=["R1"]
    assert not run(tmp_path,fp=fp,src=src)["design_pin_maps"]

def test_cad_mount_hybrid_unknown(tmp_path):
    fp=FP.replace('(at -1 0) (layers','(at -1 0) (layers').replace('pad "2" smd','pad "2" thru_hole')
    r=run(tmp_path,fp=fp)
    assert r["design_pin_maps"][0]["mount"] is None

def test_wrong_face_map_rejected(tmp_path):
    src=source();src["records"][0]["side"]="bottom"
    r=run(tmp_path,fp=FP.replace('"F.Cu"','"B.Cu"'),src=src)
    assert not r["design_pin_maps"]

def test_bom_only_dnp_stays_explicit(tmp_path):
    src=dict(confirmed_scope=True,bom_only=["R1"],records=[],bom_dnp_refs=["R1"])
    r=run(tmp_path,fp=FP.replace("dnp exclude_from_bom","exclude_from_pos_files"),src=src)
    assert r["design_pin_maps"][0]["dnp"] is True
