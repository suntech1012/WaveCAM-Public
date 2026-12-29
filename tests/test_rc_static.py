"""Post-checks for opt-in, non-polar static illustrations. No external CAD required."""
from dataclasses import replace
from math import cos, radians, sin

import pytest
from shapely.geometry import box

from clearcam.direct_contacts import Contacts
from clearcam.direct_rc import PARTS, dimensions, identity, known_columns, bindings
from clearcam.model import Aperture, Board, Flash, Layer, Point


def _example(side="top", angle=0):
    # Deliberately unrelated label, dimensions and pose. Physical centres differ
    # from library by 0.10 mm along each pin's axis. No free transform is allowed.
    a = radians(angle)
    ap = Aperture(13,"R",.68,.90,rotation=angle,pad_function="SMDPAD")
    pads, soles, flashes = [], [], []
    for pin, sign in (("1",-1), ("2",1)):
        x = .8*sign
        p = Point(8+x*cos(a),4+x*sin(a))
        flashes.append(Flash(p,ap,"D","R913",pin))
        u = .9*sign
        pads.append((pin,(u,0),box(u-.45,-.5,u+.45,.5)))
        v = .68*sign
        soles.append((v-.11,-.40,v+.11,.40))
    kind = "顶层线路" if side=="top" else "底层线路"
    board = Board(layers=[Layer("Cu",kind,flashes=flashes)])
    solid = dict(polygons=[[list(box(0,0,12,12).exterior.coords)]],thickness=1.36)
    row = dict(position=dict(side=side,cpl_xy_mm=[8,4],nominal_xy_mm=[8,4],cpl_rotation_raw=angle,
                             method="CPL+X2_centroid",drill_ids=[],site_ids=["L0:F0","L0:F1"],
                             pin_labels=["1","2"]))
    return board,solid,row,pads,soles


@pytest.mark.parametrize("side", ["top","bottom"])
@pytest.mark.parametrize("angle", [0,37,90,-90,180])
def test_static_vs_legacy_geometry(side,angle):
    pytest.importorskip("clearcam._sop")
    b,s,r,pads,soles = _example(side,angle)
    gate = Contacts(b,s)
    result = gate.verify_rc("R913",r,pads,soles[::-1])
    assert result["contacts"] == 2 and result["center_error_mm"] == pytest.approx(.1)
    assert result["pitch_mm"] == pytest.approx(1.6)
    assert result["angle"] == angle % 360 and result["origin_error_mm"] < 1e-9
    z = 1 if side=="top" else -1
    assert result["matrix"][2] == [0,0,z,z*.68]
    for pin,record in result["terminals"].items():
        assert record["clearance_mm"] == pytest.approx(.05,abs=2e-7)
        assert record["local_bounds_mm"] == soles[int(pin)-1]
    strict = dict(pattern=dict(site_map=[("1","L0:F0"),("2","L0:F1")],
                               pin1_xy_mm=result["pin1_xy_mm"]))
    with pytest.raises(ValueError,match="实际焊盘"):
        gate.verify("R913",r,strict,pads,soles)


@pytest.mark.parametrize("fault", ["rotate","reverse","shift","skew","duplicate","flipped_x2",
    "unlabelled","negative","wrong_face","drill","hole","overlap","touch","missing","overspill",
    "tiny_overspill","off_official","pad_overlap","crossed_binding","unreliable","foreign_site"])
def test_refuse_unsafe_geometry(fault):
    pytest.importorskip("clearcam._sop")
    b,s,r,pads,soles = _example()
    layer = b.layers[0]
    f,g = layer.flashes
    pos = r["position"]
    if fault in {"rotate","reverse"}:
        pos["cpl_rotation_raw"] = 90 if fault=="rotate" else 180
    elif fault=="shift":
        pos["cpl_xy_mm"] = pos["nominal_xy_mm"] = [8.003,4]
    elif fault=="skew":
        layer.flashes[:] = [replace(f,center=Point(7.2,3.997)),replace(g,center=Point(8.8,4.003))]
    elif fault=="duplicate":
        layer.flashes[1] = replace(g,pin_number="1")
    elif fault=="flipped_x2":
        layer.flashes[:] = [replace(f,pin_number="2"),replace(g,pin_number="1")]
        pos["pin_labels"] = ["2","1"]
    elif fault=="unlabelled":
        layer.flashes[0] = replace(f,component_ref="")
    elif fault=="negative":
        layer.flashes[0] = replace(f,polarity="C")
    elif fault=="wrong_face":
        pos["side"] = "bottom"
    elif fault=="drill":
        pos["drill_ids"] = ["D5"]
    elif fault=="hole":
        s["polygons"][0].append(list(box(7.30,3.95,7.35,4.05).exterior.coords))
    elif fault=="overlap":
        soles[:] = [(-.80,-.30,.1,.3),(-.1,-.30,.80,.3)]
    elif fault=="touch":
        soles[:] = [(-.80,-.30,0,.3),(0,-.30,.80,.3)]
    elif fault=="missing":
        soles.pop()
    elif fault in {"overspill","tiny_overspill"}:
        soles[0] = (-.79,-.4,-.57,.46 if fault=="overspill" else .4500003)
    elif fault=="off_official":
        pads[0] = ("1",(-.9,0),box(-1.1,-.45,-.67,.45))
    elif fault=="pad_overlap":
        layer.flashes[:] = [replace(v,aperture=replace(v.aperture,size_x=1.61)) for v in (f,g)]
    elif fault=="crossed_binding":
        pads = [("2",*pads[0][1:]),("1",*pads[1][1:])]
    elif fault=="unreliable":
        pos["method"] = "nearby"
    elif fault=="foreign_site":
        pos["site_ids"][0] = "L0:F4"
    with pytest.raises(ValueError):
        Contacts(b,s).verify_rc("R913",r,pads,soles)


def _identity():
    b = dict(mpn="CL10B103KC8NNNC",state="unknown",value="10nF 100V",source_rows=[8],
             footprint="MyLib:C0603",brand=None,sku=None)
    c = dict(ref="C872",value=b["value"],dnp=False,footprint="C0603",issue="",source_row=7,
             x_mm=20,y_mm=-8,side="bottom",rotation_raw=-53)
    u = dict(bom=b,cpl_records=[c],ref="C872",dnp=False,fitted=None)
    r = dict(identity=dict(mpn=b["mpn"],fitted=None,value=b["value"]),
             position=dict(cpl_xy_mm=[20,-8],cpl_rotation_raw=-53,side="bottom"))
    return r,u,b,c


def test_exact_code_evidence_and_missing_rating():
    r,u,b,c = _identity()
    part,proof = identity("C872",r,u)
    assert part.volts == proof["bom_volts"] == 100
    assert proof["rotation_raw"] == -53 and proof["bom_row"]==8
    r["identity"]["value"] = c["value"] = b["value"] = "10nF"
    assert identity("C872",r,u)[1]["bom_volts"] is None


@pytest.mark.parametrize("fault", ["dnp","not_fitted","bom_state","cpl_dnp","polarity","bad_brand",
    "rating","value","suffix","missing_mpn","mpn_swap","invalid_sku","wrong_family","angle","side"])
def test_identity_blocks_conflicts(fault):
    r,u,b,c = _identity()
    if fault=="dnp": u["dnp"] = True
    if fault=="not_fitted": u["fitted"] = False
    if fault=="bom_state": b["state"] = "dnp"
    if fault=="cpl_dnp": c["dnp"] = True
    if fault=="polarity": c["footprint"] = "CP_0603_Polarized"
    if fault=="bad_brand": b["brand"] = "Yageo"
    if fault in {"value","rating"}:
        r["identity"]["value"] = c["value"] = b["value"] = "10nF 16V" if fault=="rating" else "10mF 100V"
    if fault=="suffix": r["identity"]["mpn"] = b["mpn"] = b["mpn"][:-1]
    if fault=="missing_mpn": b["mpn"] = None
    if fault=="mpn_swap": r["identity"]["mpn"] = "CL10B474KA8NNNC"
    if fault=="invalid_sku": b["sku"] = "DNP"
    if fault=="wrong_family": r["identity"]["mpn"] = b["mpn"] = "0603WAF1002T5E"
    if fault=="angle": c["rotation_raw"] = 53
    if fault=="side": c["side"] = "top"
    with pytest.raises(ValueError):
        identity("C872",r,u)


@pytest.mark.parametrize("column", [b"Polarity",b"Voltage",b"Status",b"DNP2",b"MPN"])
def test_unmapped_and_ambiguous_columns_block_only_new_path(column):
    raw = dict(bom=b"Designator,MPN,DNP\r\nC12,x,no\r\n",cpl=b"Ref,Val\nC12,10nF\n")
    assert known_columns(raw)
    raw["bom"] = b"Designator,MPN,DNP,"+column+b"\nC12,x,no,unknown\n"
    assert not known_columns(raw)


@pytest.mark.parametrize("fault",["missing_height","unknown_step_z","nan","short","x","y","z","tolerance"])
def test_all_axes_required(fault):
    pytest.importorskip("clearcam._sop")
    p = PARTS["0603WAF1002T5E"]
    d = list(p.lwh_mm)
    assert min(dimensions(p,d)["worst_ratio"]) == pytest.approx(.35/.45)
    if fault=="missing_height": p = replace(p,lwh_mm=(1.6,.8,None))
    if fault=="unknown_step_z": d[2] = None
    if fault=="nan": d[2] = float("nan")
    if fault=="short": d.pop()
    if fault in ("x","y","z"): d["xyz".index(fault)] *= .699999
    if fault=="tolerance": d[2] = .51  # nominal passes, .35/.51 fails
    with pytest.raises(ValueError):
        dimensions(p,d)


@pytest.mark.parametrize("fault",["alternate_model","alternate_path","unchecked","wrong_series",
    "additional_solution","missing_peer","new_conflict","other_pattern","approval","different_sha"])
def test_no_fallback_for_another_model_or_unresolved_blockers(fault):
    entry = dict(footprint="Resistor_SMD:R_0603_1608Metric",tier="NOMINAL_STANDARD",status="AVAILABLE",
                 basis="package_class_value_x2_pitch",mount="SMT",source_sha256="e"*64,
                 path="Resistor_SMD.3dshapes/R_0603_1608Metric.step",footprint_bytes_checked=True,
                 step_bytes_checked=True,pattern=dict(local_sites=2,physical_sites=2,rigid_solutions=0,
                                                      blockers=["pitch_or_layout_conflict"]))
    alt = dict(entry,footprint=entry["footprint"]+"_Pad0.98x0.95mm_HandSolder")
    entry["other_bindings"] = [alt]
    row = dict(denominator_eligible=True,ranked=[entry],unavailable_or_rejected=[],
               assembly_approved=False,production_approved=False,animation_allowed=False,
               manufacturing_allowed=False,physical_fit_verified=False,exact_placement_allowed=False,
               automatic_on_board_display=False,substitutable=False,
               pose=dict(status="BLOCKED",model_sha256=entry["source_sha256"],blockers=[
                  "angle_agreement_unverified","board_thickness_unverified","engineering_alternative_only",
                  "face_direction_pin1_or_conventions_not_attested","origin_agreement_unverified",
                  "pitch_or_layout_conflict","unique_pin1_not_verified"]))
    part = PARTS["0603WAF1002T5E"]
    assert list(bindings(row,entry,part)) == [entry,alt]
    if fault=="alternate_model": alt["source_sha256"] = "b"*64
    if fault=="alternate_path": alt["path"] = "LED_SMD.3dshapes/LED_0603.step"
    if fault=="unchecked": alt["step_bytes_checked"] = False
    if fault=="wrong_series": alt["footprint"] = "Resistor_SMD:R_0402_1005Metric"
    if fault=="additional_solution": row["ranked"].append(alt)
    if fault=="missing_peer": row["unavailable_or_rejected"].append("file_not_found")
    if fault=="new_conflict": row["pose"]["blockers"].append("cpl_rotation_conflict")
    if fault=="other_pattern": alt["pattern"]["blockers"].append("overlapping_copper")
    if fault=="approval": row["animation_allowed"] = True
    if fault=="different_sha": row["pose"]["model_sha256"] = "b"*64
    with pytest.raises(ValueError):
        list(bindings(row,entry,part))
