import json
import pytest
from clearcam.dfm_company import Facts,review
from clearcam.dfm_kicad_cad import audit_cad
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_cad_profile import prove_design_profile
from clearcam.project import load_directory
from test_dfm_design_via import fixture


def setup(folder, *, cad_extra="", cad_outline='(gr_rect (start 0 0) (end 4 -3) (layer "Edge.Cuts") (fill no))', raw_change=lambda s:s, job_change=lambda j:j, confirmed=True):
    fixture(folder)
    p=folder/"edge.gbr"
    raw=p.read_text(encoding="ascii").replace("%TF.FileFunction,Profile*%","%TF.GenerationSoftware,KiCad,Pcbnew,9.0.7*%%TF.ProjectId,test,abc,R1*%%TF.FileFunction,Profile,NP*%",1).replace("%TF.FilePolarity,Positive*%", "",1).replace("%ADD10C,0.1*%","%TA.AperFunction,Profile*%%ADD10C,0.1*%",1)
    p.write_text(raw_change(raw),encoding="ascii")
    path=folder/"board.gbrjob";job=json.loads(path.read_text(encoding="ascii"));job["GeneralSpecs"]["ProjectId"]["GUID"]="abc";path.write_text(json.dumps(job_change(job)),encoding="ascii")
    path=folder/"board.kicad_pcb";cad=path.read_text(encoding="ascii");path.write_text(cad.rstrip()[:-1]+" "+cad_outline+" "+cad_extra+")",encoding="ascii")
    b=load_directory(folder);inv=audit_cad(b,dict(confirmed_scope=confirmed,records=[],bom_only=[],standalone_cad=True),path,origin_mode="board",confirmed=confirmed)["design_smd_inventory"]
    return b,inv


def rule(b,inv,ev=None,title="核对单板形状、结构和制造边界",scope="所有 PCB",evidence="已确认板框、外形图"):
    catalog=dict(source="fixture",rules=[dict(id="4.1.4a",title=title,scope=scope,check="",evidence=evidence)],thresholds=dict(silk=.075))
    return review(b,catalog,Facts(),native_smd_inventory=inv,evidence=ev)[0][1]


def test_exact_profile_job_and_cad_design_only(tmp_path):
    b,inv=setup(tmp_path)
    proof=prove_design_profile(Snapshot(b),inv)
    assert proof and proof["edges"]==4 and proof["bounds"]==(0,0,4,3)
    r=rule(b,inv);assert r.status=="规则判定符合" and "仅名义设计" in r.note and "4/4" in r.note
    assert b.confirmed_dfm_profile is None
    assert rule(b,None).status!="规则判定符合"
    assert rule(b,inv,evidence="客户外形公差").status!="规则判定符合"
    assert rule(b,inv,ev={"conflict":True}).status!="规则判定符合"
    assert rule(b,inv,ev={"board_revision":"R2"}).status!="规则判定符合"


@pytest.mark.parametrize("kw",[
    dict(confirmed=False),
    dict(cad_outline='(gr_rect (start 0 0) (end 4.001 -3) (layer "Edge.Cuts") (fill no))'),
    dict(cad_extra='(gr_line (start 1 1) (end 2 1) (layer "Edge.Cuts"))'),
    dict(cad_extra='(gr_arc (start 1 1) (mid 2 2) (end 3 1) (layer "Edge.Cuts"))'),
    dict(cad_extra='(zone (net 0) (layer "Edge.Cuts") (keepout (tracks allowed)) (filled_polygon (layer "Edge.Cuts")))'),
    dict(raw_change=lambda s:s.replace("%ADD10C,0.1*%","%TF.FilePolarity,Negative*%%ADD10C,0.1*%")),
    dict(raw_change=lambda s:s.replace("ProjectId,test,abc,R1","ProjectId,test,abc,R2")),
    dict(raw_change=lambda s:s.replace("AperFunction,Profile","AperFunction,Other")),
    dict(raw_change=lambda s:s.replace("X0Y0D01*M02*","X50Y0D01*M02*")),
    dict(raw_change=lambda s:s.replace("Pcbnew,9.0.7","Pcbnew,9.0.8")),
])
def test_uncertain_profile_never_passes(tmp_path,kw):
    b,inv=setup(tmp_path,**kw)
    assert prove_design_profile(Snapshot(b),inv) is None
    assert rule(b,inv).status!="规则判定符合"


def test_explicit_unfilled_rule_area_not_a_cutout_but_not_certified(tmp_path):
    b,inv=setup(tmp_path,cad_extra='(zone (net 0) (layer "Edge.Cuts") (keepout (tracks allowed)))')
    r=rule(b,inv);assert r.status=="规则判定符合" and "禁布区" in r.note


@pytest.mark.parametrize("name",["board.kicad_pcb","board.gbrjob","edge.gbr"])
def test_source_mutation_invalidates(tmp_path,name):
    b,inv=setup(tmp_path)
    with (tmp_path/name).open("ab") as f:f.write(b"\n")
    assert rule(b,inv).status!="规则判定符合"


def _board_edge_rows(board, inv=None, facts=None, evidence=None):
    from clearcam.dfm import analyze,load_rules
    return [r for r in analyze(board,load_rules(),native_profile_inventory=inv,native_profile_facts=facts,native_profile_evidence=evidence) if r[1]=="板外孔"]


def test_board_hole_containment_exact_nominal_not_clearance_limit(tmp_path):
    b,inv=setup(tmp_path)
    assert all(r[0]!="规则判定符合" for r in _board_edge_rows(b))
    out=_board_edge_rows(b,inv,Facts())
    assert len(out)==1 and out[0][0]=="规则判定符合" and out[0][3]==0.0
    assert out[0][2]>0 and "2/2" in out[0][8] and "不是采购孔边距" in out[0][8]
    assert all(r[0]!="规则判定符合" for r in _board_edge_rows(b,inv,Facts(),{"conflict":True}))


@pytest.mark.parametrize("x,status",[("4.200","规则判定不符合"),("3.850",None)])
def test_board_hole_outside_and_exact_touch(tmp_path,x,status):
    setup(tmp_path)
    p=tmp_path/"holes.drl";p.write_text(p.read_text(encoding="ascii").replace("X1.000Y1.000",f"X{x}Y1.000"),encoding="ascii")
    p=tmp_path/"board.kicad_pcb";p.write_text(p.read_text(encoding="ascii").replace("(at 1.0004 -1)",f"(at {x} -1)"),encoding="ascii")
    b=load_directory(tmp_path);inv=audit_cad(b,dict(confirmed_scope=True,records=[],bom_only=[],standalone_cad=True),p,origin_mode="board",confirmed=True)["design_smd_inventory"]
    out=_board_edge_rows(b,inv,Facts())
    if status:
        assert len(out)==1 and out[0][0]==status and out[0][2]<0
    else:
        assert all(r[0] not in ("规则判定符合","规则判定不符合") for r in out)


def test_analytic_arc_midpoint_and_reversed_orientation():
    from clearcam.dfm_cad_profile import _source_segment,_match_segments
    from clearcam.model import Aperture,Point,Draw
    ap=Aperture(10,"C",.1,pad_function="PROFILE")
    a,b,c=Point(1,0),Point(0,1),Point(0,0)
    line1,_=_source_segment(Draw(b,c,ap));line2,_=_source_segment(Draw(c,a,ap))
    arc,ex=_source_segment(Draw(a,b,ap,arc=True,clockwise=False,center=c))
    reverse,_=_source_segment(Draw(b,a,ap,arc=True,clockwise=True,center=c))
    expected=[("arc",arc[1],(.707107,.707107)),line1,line2]
    assert len(_match_segments([arc,line1,line2],expected))==3
    assert len(_match_segments([reverse,line1,line2],expected))==3
    wrong,_=_source_segment(Draw(a,b,ap,arc=True,clockwise=True,center=c))
    with pytest.raises(ValueError):_match_segments([wrong,line1,line2],expected)
    with pytest.raises(ValueError):_match_segments([arc,line1,line2],[("arc",arc[1],(.7071,.7071)),line1,line2])
    with pytest.raises(ValueError):_match_segments([arc,arc,line2],expected)
    assert max(x for x,y in ex)==1 and max(y for x,y in ex)==1


def test_multiple_disconnected_cycles_are_not_one_profile():
    from clearcam.dfm_cad_profile import _line,_match_segments
    src=[_line((0,0),(1,0)),_line((1,0),(0,1)),_line((0,1),(0,0)),_line((4,4),(5,4)),_line((5,4),(4,5)),_line((4,5),(4,4))]
    with pytest.raises(ValueError):_match_segments(src,src)

def test_nonrectangular_margin_uses_whole_bore_not_bbox():
    from shapely.geometry import Polygon,Point
    from clearcam.measure import MeasuredHole
    from clearcam.dfm_cad_profile import _curve_hole_margin
    rounded=Point(0,0).buffer(2,quad_segs=96)
    assert _curve_hole_margin(rounded,MeasuredHole(0,0,.3,.3))>1.8
    # Corner fits bounding rectangle, but not circle.
    with pytest.raises(ValueError):
        _curve_hole_margin(rounded,MeasuredHole(1.8,1.8,.2,.2))
    notch=Polygon([(0,0),(5,0),(5,5),(3,5),(3,2),(2,2),(2,5),(0,5)])
    assert _curve_hole_margin(notch,MeasuredHole(1,3,.3,.3))>.8
    # Slot endpoints inside, centerline crosses the notch.
    with pytest.raises(ValueError):
        _curve_hole_margin(notch,MeasuredHole(2.5,3,3.3,.3,0,"slot"))
    # Axis inside but radius crosses the boundary.
    assert _curve_hole_margin(notch,MeasuredHole(1.94,3,.2,.2))<0
    assert abs(_curve_hole_margin(notch,MeasuredHole(1.9,3,.2,.2)))<1e-9
    assert _curve_hole_margin(notch,MeasuredHole(1,1,1.4,.3,0,"slot"))>0
    with pytest.raises(ValueError):
        _curve_hole_margin(notch,MeasuredHole(1,1,.3,.2,0,"ellipse"))

@pytest.mark.parametrize("points,passes",[
    ([(0,0),(4,0),(4,3),(1,3),(0,2)],True),
    ([(0,0),(4,0),(4,3),(3.5,3),(3.5,.8),(2.5,.8),(2.5,3),(0,3)],False),
    ([(0,0),(4,0),(4,3),(3.3501,3),(3.3501,.5),(2,0.5),(2,3),(0,3)],False),
])
def test_native_nonrectangular_outline_complete_path(tmp_path,points,passes):
    cmd="".join(f"X{round(x*1e6)}Y{round(y*1e6)}D01*" for x,y in points[1:]+points[:1])
    old="X4000000Y0D01*X4000000Y3000000D01*X0Y3000000D01*X0Y0D01*"
    cad=" ".join(f'(gr_line (start {a[0]} {-a[1]}) (end {b[0]} {-b[1]}) (layer "Edge.Cuts"))'
                 for a,b in zip(points,points[1:]+points[:1]))
    b,inv=setup(tmp_path,cad_outline=cad,raw_change=lambda s:s.replace(old,cmd))
    proof=prove_design_profile(Snapshot(b),inv)
    assert proof and not proof["rectangular"]
    rows=_board_edge_rows(b,inv,Facts())
    assert any(r[0]=="规则判定符合" for r in rows)==passes
    if passes:
        assert len(rows)==1 and rows[0][2]>.1 and "5" in rows[0][8]
    assert all(r[0]!="规则判定符合" for r in _board_edge_rows(b,inv,Facts(),{"conflict":True}))
