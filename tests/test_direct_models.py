"""SOP three-source integration. No downloaded fixtures needed for this suite."""
from dataclasses import replace
from math import cos, radians, sin

import pytest
from shapely.geometry import box

from clearcam.direct_contacts import Contacts, candidates
from clearcam.direct_models import analyze_sources
from clearcam.gerber import GerberParser
from clearcam.model import Aperture, Board, Flash, Layer, Point


@pytest.mark.parametrize("legacy", [False,True])
def test_x2_flash_scope_and_deletion(legacy):
    def attr(value):
        return ("G04 #@! " + value + "*") if legacy else ("%" + value + "*%")
    text = ("%FSLAX46Y46*%%MOMM*%" + attr("TA.AperFunction,SMDPad,CuDef")
            + "%ADD10R,1X1*%" + attr("TD") + "D10*"
            + attr("TO.P,TB_PWR1,1,VCC") + attr("TO.N,N1") + "X1000000Y1000000D03*"
            + attr("TD.N") + "X2000000D03*" + attr("TD.P") + "X3000000Y1000000D03*"
            + attr("TO.P,IC9,2") + attr("TO.C,IC10") + "X4000000Y1000000D03*"
            + attr("TO.P,IC9,3") + "X5000000Y1000000D03*" + attr("TD")
            + "X6000000Y1000000D03*" + attr("TO.P,IC9,4") + attr("TO.P")
            + "X7000000Y1000000D03*M02*")
    l = GerberParser().parse(text)
    # Private parser keeps an independent TO.C conflicting with TO.P until explicitly deleted.
    assert [(v.component_ref,v.pin_number) for v in l.flashes] == [
        ("TB_PWR1","1"),("TB_PWR1","1"),("",""),("",""),("",""),("",""),("","")]
    assert all(f.aperture.pad_function=="SMDPAD" for f in l.flashes)
    assert any("X2" in w for w in l.warnings)



@pytest.mark.parametrize("legacy", [False,True])
def test_independent_component_scope_and_reset(legacy):
    def attr(value):
        return ("G04 #@! " + value + "*") if legacy else ("%" + value + "*%")
    text=("%FSLAX46Y46*%%MOMM*%%ADD10R,1X1*%D10*"
          +attr("TO.P,IC9,1")+attr("TO.C,IC10")+"X1000000Y1000000D03*"
          +attr("TO.P,IC9,2")+"X2000000D03*"
          +attr("TD.C")+"X3000000D03*"
          +attr("TO.P")+"X4000000D03*M02*")
    l=GerberParser().parse(text)
    assert [(f.component_ref,f.pin_number) for f in l.flashes]==[
        ("",""),("",""),("IC9","2"),("","")]
    assert any("X2" in w for w in l.warnings)


def test_does_not_promote_random_comments():
    text = "%FSLAX46Y46*%%MOMM*%%ADD11R,1X1*%D11*G04 TO.P,Z4,3*X0Y0D03*M02*"
    assert not GerberParser().parse(text).flashes[0].component_ref


@pytest.mark.parametrize("opts", [{},{"confirmed":1},{"confirmed":True,"unit":"mil"}])
def test_no_implicit_convention_or_unit(opts):
    with pytest.raises(ValueError):
        analyze_sources(None,None,"","","","",**opts)


def _gate():
    best = dict(tier="SIMILAR_STATIC", status="AVAILABLE",rank=1,score=200,other_bindings=[],
                footprint_bytes_checked=True,step_bytes_checked=True,source_sha256="a"*64,
                mount="SMT",body=dict(target_mm=[10,20,30],candidate_mm=[7,14,21]),
                pattern=dict(blockers=[],rigid_solutions=1,pin1_xy_mm=[3,1],max_center_delta_mm=0))
    row = dict(lookup=best["tier"],excluded=[],lookup_blockers=[],ranked=[best],
               position=dict(status="NOMINAL",blockers=[]),
               pose=dict(blockers=["engineering_alternative_only"], origin_delta_mm=0,
                         ccw_delta_deg=0, model_sha256=best["source_sha256"]))
    raw = dict(status="unverified",dnp=False,bom=dict(source_rows=[3],source_records=[dict(fields={})]),
               cpl_records=[dict()])
    return row,raw,best


@pytest.mark.parametrize("fault", ["DNP","duplicate","tie","multiple","pattern","wrong_hash","angle","conflict"])
def test_hard_failures_not_replaced_by_name(fault):
    row,raw,best = _gate()
    if fault=="DNP":
        raw["dnp"]=True
    if fault=="duplicate":
        raw["cpl_records"].append({})
    if fault=="tie":
        row["ranked"].append(dict(best))
    if fault=="multiple":
        best["other_bindings"].append({})
    if fault=="pattern":
        best["pattern"]["blockers"]=["pitch_or_layout_conflict"]
    if fault=="wrong_hash":
        row["pose"]["model_sha256"]="b"*64
    if fault=="angle":
        row["pose"]["blockers"].append("cpl_rotation_conflict")
    if fault=="conflict":
        raw["bom"]["mpn"]="ABC"
        raw["cpl_records"][0]["mpn"]="DEF"
    with pytest.raises(ValueError):
        candidates(row,raw)


@pytest.mark.parametrize("dims,ok", [([7,14,21],True),([6.999,14,21],False),
                                     ([10,20,45],False),([10,20,None],False)])
def test_sop_body_axes_and_threshold(dims, ok):
    pytest.importorskip("clearcam._sop")
    row,raw,best = _gate()
    best["body"]["candidate_mm"]=dims
    if ok:
        assert candidates(row,raw) is best
    else:
        with pytest.raises(ValueError):
            candidates(row,raw)


def arrangement(side,angle):
    # Known asymmetric local pattern, including non-zero local Y and pin 1.
    ap = Aperture(10,"R",1.,1.,rotation=angle,pad_function="SMDPAD")
    kind = "顶层线路" if side=="top" else "底层线路"
    centers = [(-1,1),(1,0)]
    pads, soles, flashes = [], [], []
    theta = radians(angle)
    sign = 1 if side=="top" else -1
    for i,(x,y) in enumerate(centers,1):
        p = Point(5+x*cos(theta)-sign*y*sin(theta),5+x*sin(theta)+sign*y*cos(theta))
        flashes.append(Flash(p,ap,"D","Q101",str(i)))
        pads.append((str(i),(x,y),box(x-.5,y-.5,x+.5,y+.5)))
        soles.append((x-.25,y-.25,x+.25,y+.25))
    board = Board(layers=[Layer("Cu",kind,flashes=flashes)])
    solid = dict(polygons=[[list(box(0,0,10,10).exterior.coords)]],thickness=1.2)
    row = dict(position=dict(side=side,cpl_xy_mm=[5,5],nominal_xy_mm=[5,5],cpl_rotation_raw=angle))
    best = dict(pattern=dict(site_map=[["1","L0:F0"],["2","L0:F1"]],pin1_xy_mm=[flashes[0].center.x,flashes[0].center.y]))
    return board,solid,row,best,pads,soles


@pytest.mark.parametrize("side",["top","bottom"])
@pytest.mark.parametrize("angle",[0,37,90,-90,180])
def test_confirmed_right_handed_pose_and_real_contacts(side,angle):
    pytest.importorskip("clearcam._sop")
    b,s,r,best,pads,soles = arrangement(side,angle)
    result = Contacts(b,s).verify("Q101",r,best,pads,soles)
    m = result["matrix"]
    sign = 1 if side=="top" else -1
    assert m[2]==[0,0,sign,.6*sign]
    assert (m[0][0]*m[1][1]-m[0][1]*m[1][0])*m[2][2] == pytest.approx(1.)
    assert result["center_error_mm"]<1e-9


@pytest.mark.parametrize("fault", ["hole","clear","pin","side","wrong_rotation","shift","repeat","outside","placeholder"])
def test_physical_refusal(fault):
    pytest.importorskip("clearcam._sop")
    b,s,r,best,pads,soles = arrangement("bottom",90)
    l = b.layers[0]
    f = l.flashes[0]
    if fault=="hole":
        s["polygons"][0].append(list(box(5.91,3.91,6.09,4.09).exterior.coords))
    if fault=="clear":
        l.flashes[0]=replace(f,polarity="C")
    if fault=="pin":
        l.flashes[0]=replace(f,pin_number="7")
    if fault=="side":
        r["position"]["side"]="top"
    if fault=="wrong_rotation":
        r["position"]["cpl_rotation_raw"]=-90
    if fault=="shift":
        l.flashes[0]=replace(f,center=Point(f.center.x+.003,f.center.y))
    if fault=="repeat":
        soles[0]=soles[1]
    if fault=="outside":
        soles[0]=(-1.6,.7,-.8,1.3)
    if fault=="placeholder":
        l.flashes[0]=replace(f,aperture=replace(f.aperture,shape="MACRO",macro_geometry=()))
    with pytest.raises(ValueError):
        Contacts(b,s).verify("Q101",r,best,pads,soles)


def test_occ_double_sweep_is_not_a_centroid_test():
    pytest.importorskip("clearcam._sop")
    pytest.importorskip("OCP")
    from clearcam._sop import dip
    part = dip.occ.cylinder(.49,2.4,(0,0,-1.2))
    holes = [dict(plated=True,physical_id="h",diameter_mm=1.,drill_xy_mm=[0.,0.])]
    nominal = dip._sweep(part,holes,0,.01)
    conservative = dip._sweep(part,holes,dip.SHRINK,.01)
    assert nominal["passed"] and not conservative["passed"]
    assert conservative["outside_mm3"]>0 and conservative["outside_solids"]==1
