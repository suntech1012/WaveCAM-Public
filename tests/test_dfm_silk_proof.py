from clearcam.dfm_full import enrich_review,silk_gap
from clearcam.dfm_company import Facts,Result,PENDING
from clearcam.model import Board,Layer,Flash,Point,Aperture

def board(gap=0,explicit=True,other_complete=False):
    p=Point(0,0);cu=Layer("c","顶层线路",file_polarity="positive" if explicit else "",flashes=[Flash(p,Aperture(1,"R",1,1))])
    mask=Layer("m","顶层阻焊",file_polarity="negative",flashes=[Flash(p,Aperture(2,"R",1,1))])
    ink=Layer("i","顶层丝印",file_polarity="positive",flashes=[Flash(Point(.7+gap,0),Aperture(3,"R",.4,.4))])
    layers=[cu,mask,ink]
    if other_complete:
        layers.extend([Layer("bc","底层线路",file_polarity="positive",flashes=[Flash(p,Aperture(1,"R",1,1))]),
                       Layer("bm","底层阻焊",file_polarity="negative",flashes=[Flash(p,Aperture(2,"R",1,1))]),
                       Layer("bi","底层丝印",file_polarity="positive",flashes=[Flash(Point(2,0),Aperture(3,"R",.4,.4))])])
    return Board(layers=layers)

def rows():
    return [(dict(id="4.4.1b",title="核对丝印与暴露铜、焊盘和基准点净距",scope="同面正片图层可核时",check="silk",evidence="fixture"),Result(PENDING,"missing")),
            (dict(id="T21.02",title="核对丝印是否覆盖焊盘",scope="有丝印及同面焊盘",check="silk",evidence="fixture"),Result(PENDING,"missing"))]

def test_positive_overlap_independent_of_other_face_and_scope():
    b=board(-.2)
    p={};r=silk_gap(b,proof=p)
    assert r[2] is False and p["best"]["area"]>0 and p["best"]["robust_area"]>0
    r=[v for _,v in enrich_review(b,rows(),Facts(),silk_limit=.075)]
    assert r[0].status=="规则判定不符合" and r[0].xy[0]>=.3
    assert r[1].status=="风险候选"

def test_verified_small_gap_is_violation_not_unverified_partial():
    assert enrich_review(board(.04),rows(),Facts(),silk_limit=.075)[0][1].status=="规则判定不符合"
    assert enrich_review(board(.04,explicit=False),rows(),Facts(),silk_limit=.075)[0][1].status=="风险候选"
    assert enrich_review(board(.2),rows(),Facts(),silk_limit=.075)[0][1].status!="规则判定符合"
    assert enrich_review(board(.2,other_complete=True),rows(),Facts(),silk_limit=.075)[0][1].status=="规则判定符合"


def test_declared_empty_legend_closes_no_overlap_not_missing():
    b=board(.2)
    assert silk_gap(b)[2] is False
    b.explicit_empty_legend["bottom"]="source.clearly.empty.gbo"
    proof={}
    assert silk_gap(b,proof=proof)[2] is True
    assert proof["explicit_empty_legend"]==["bottom"]
    r=[v for _,v in enrich_review(b,rows(),Facts(),silk_limit=.075)]
    assert all(v.status=="规则判定符合" for v in r)

def test_empty_declaration_cannot_hide_nonempty_contradiction():
    b=board(.2,other_complete=True)
    b.explicit_empty_legend["bottom"]="conflicting"
    # A real bottom layer remains evaluated, even if a stale declaration exists.
    b.layers[-1].flashes=[Flash(Point(0,0),Aperture(3,"R",.4,.4))]
    assert enrich_review(b,rows(),Facts(),silk_limit=.075)[0][1].status=="规则判定不符合"
