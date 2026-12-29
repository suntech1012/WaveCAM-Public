import pytest
from clearcam.model import Board
from clearcam.odb_pin_features import associate_pin_features,evidence_rows,_feature_index,_fid_refs


def data(*lines):return ("\n".join(lines)+"\n").encode("ascii")


BASE="steps/a/"
EDA=BASE+"eda/data"
TOP=BASE+"layers/top/features"
BOT=BASE+"layers/bottom/features"
PASTE=BASE+"layers/paste/features"
L=[(1,("paste",dict(TYPE="SOLDER_PASTE",CONTEXT="BOARD",POLARITY="POSITIVE"))),
   (2,("top",dict(TYPE="SIGNAL",CONTEXT="BOARD",POLARITY="POSITIVE"))),
   (3,("bottom",dict(TYPE="SIGNAL",CONTEXT="BOARD",POLARITY="POSITIVE")))]
PIN=dict(side="T",component_ordinal=0,toeprint_ordinal=0,net_index=1,subnet_index=1,
         ref="R1",x_mm=2.,y_mm=3.,pin_index=1)
PRE=("NET $NONE$","NET GND","SNT VIA","SNT TOP T 0 0")
# LYR intentionally differs from matrix row order.
HEAD=("LYR bottom paste top",)+PRE
F=("UNITS=MM","F 2","$0 r100","P 0 0 0 P 0 0","P 2 3 0 P 0 0")


def run(links=("FID C 2 1","FID C 1 1"),top=F,head=HEAD,other=None,layers=L,pins=(PIN,)):
    b=Board(preview_only_reason="preview",reported_odb_pins={"matched":list(pins)})
    files={EDA:data(*head,*links),TOP:data(*top),BOT:data(*F),PASTE:data(*F)}
    if other:files.update(other)
    associate_pin_features(b,files,BASE,layers,set())
    assert b.preview_only_reason=="preview"
    return b.reported_odb_features


def test_lyr_not_matrix_order_and_paste_not_copper():
    r=run()
    assert r["counts"]=={"linked_features":2,"center_agrees":1}
    a,b=r["pins"][0]["feature_links"]
    assert a["layer"]=="top" and a["layer_type"]=="SIGNAL"
    assert b["layer_type"]=="SOLDER_PASTE" and "center_offset_mm" not in b
    assert evidence_rows(r)[0][0]=="资料补充"


def test_surface_counts_once_and_skipped_text_keeps_ordinal():
    r=_feature_index(data("UNITS=MM","F 3","$0 r100","S P 0","OB 0 0 I","OS 1 0","OE","SE","T ignored","P 2 3 0 P 0 0"),{2})
    assert r[2]["x_mm"]==2


@pytest.mark.parametrize("top",[
 ("UNITS=MM","F 99","$0 r100","P 2 3 0 P 0 0"),
 ("F 2","$0 r100","P 0 0 0 P 0 0","P 2 3 0 P 0 0"),
 ("UNITS=MM","F 2","$0 r100","UNKNOWN","P 0 0 0 P 0 0","P 2 3 0 P 0 0")
])
def test_unverified_sequence_is_not_adopted(top):
    r=run(top=top)
    assert r["counts"]["unverified_link"]==1 and r["layer_errors"]
    assert evidence_rows(r)[1][0]=="待补证据"


@pytest.mark.parametrize("links",[
 ("FID C 7 1",),("FID C 2 99",),("FID C 2 -1",),("FID C 2 1","FID C 2 1")
])
def test_bounds_malformed_duplicate(links):
    r=run(links=links)
    assert r["counts"]["unverified_link"]==1 and r["counts"]["unresolved_links"]>=1


def test_no_fid_is_not_a_defect():
    r=run(links=())
    assert r["counts"]=={"no_fid":1}
    assert evidence_rows(r)[1][0]=="待补证据"


def test_inner_pad_not_claimed_global_outer():
    r=run(links=("FID C 0 1",))
    assert r["counts"]["no_global_outer_positive_flash"]==1


def test_negative_pad_is_not_positive_contact():
    r=run(top=F[:-1]+("P 2 3 0 N 0 0",))
    assert r["counts"]["no_global_outer_positive_flash"]==1


def test_offset_candidate_is_not_automatic_defect():
    r=run(top=F[:-1]+("P 2.1 3 0 P 0 0",))
    assert r["counts"]["center_offset"]==1
    assert r["pins"][0]["feature_links"][0]["center_offset_mm"]==pytest.approx(.1)
    assert evidence_rows(r)[1][0]=="待补证据"


def test_inch_scale():
    r=run(top=("UNITS=INCH",)+F[1:-1]+("P 0.07874015748 0.11811023622 0 P 0 0",))
    assert r["counts"]["center_agrees"]==1


def test_multiple_lyr_is_rejected():
    with pytest.raises(ValueError):_fid_refs(data("LYR A","LYR B",*PRE,"FID C 0 0"))


def test_other_step_not_used():
    r=run(other={TOP:None,"steps/wrong/layers/top/features":data(*F)})
    assert r["counts"]["unverified_link"]==1
