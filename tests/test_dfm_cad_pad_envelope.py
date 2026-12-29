import hashlib
import pytest
from clearcam.dfm_cad_pad_envelope import prove_all_pads,_flash_scoped_copper
from clearcam.dfm_mask_bridge import fingerprint
from clearcam.dfm_pasted_pad import _exact
from clearcam.gerber import parse_gerber
from clearcam.model import Board,Layer,Point,Flash,Aperture

def fixture(tmp_path,*,custom_radius=.8,via_x=10,missing_pad=False,nonflash=False,wrong_via=False):
    header=lambda face: f"%TF.FileFunction,Copper,L{1 if face=='Top' else 2},{face}*%%TF.FilePolarity,Positive*%%FSLAX46Y46*%%MOMM*%"
    ap="%TA.AperFunction,ComponentPad*%%ADD10C,1*%%TD*%%TA.AperFunction,SMDPad,CuDef*%%ADD11R,1X1*%%TD*%%TA.AperFunction,ViaPad*%%ADD12C,.6*%%TD*%%TA.AperFunction,Conductor*%%ADD13C,.2*%%TD*%"
    common="D10*%TO.P,J1,1*%X2000000Y0D03*%TD*%"
    up="" if missing_pad else "D11*%TO.P,U1,1*%X0Y0D03*%TD*%"
    end="D12*X10000000Y0D03*%TD*%M02*"
    top=tmp_path/"top.gtl";bottom=tmp_path/"bottom.gbl"
    extra="D13*%TO.P,U1,1*%X0Y0D02*X1000000Y0D01*%TD*%" if nonflash else ""
    top.write_text(header("Top")+ap+common+up+extra+end,encoding="utf8")
    bottom.write_text(header("Bot")+ap+common+end,encoding="utf8")
    dr=tmp_path/"d.drl";dr.write_text("synthetic drill fixture",encoding="utf8")
    f=Flash(Point(10,0),Aperture(1,"C",.3))
    d=Layer("d","钻孔",source=dr,drill_span=(1,2),drill_depth="through",
            native_drill_function={1:"via"},native_drill_plating={1:True},drill_plated=True,flashes=[f])
    b=Board("fixture",[parse_gerber(top),parse_gerber(bottom),d])
    # Native custom primitive may extend beyond the flash anchor; conservative
    # CAD radius catches this, without assuming macro approximations.
    cad=tmp_path/"b.kicad_pcb"
    cad.write_text(f"""(kicad_pcb (version 20241229)
        (footprint "custom" (layer "F.Cu") (at 0 0) (property "Reference" "U1")
          (attr smd) (pad "1" smd custom (at 0 0) (size 1 1) (layers "F.Cu")
            (options (clearance outline) (anchor rect))
            (primitives (gr_circle (center 0 0) (end {custom_radius} 0) (width 0) (fill yes)))))
        (footprint "tht" (layer "F.Cu") (at 2 0) (property "Reference" "J1")
          (attr through_hole) (pad "1" thru_hole circle (at 0 0) (size 1 1)
            (drill .5) (layers "*.Cu" "*.Mask")))
        (via (at {via_x if not wrong_via else via_x+.1} 0) (size .6) (drill .3) (layers "F.Cu" "B.Cu")))""",encoding="utf8")
    raw={"board_key":fingerprint(b),"cad_file":str(cad),"cad_sha":hashlib.sha256(cad.read_bytes()).hexdigest(),"origin":[0.,0.]}
    return b,{"all_pad_source":raw},[_exact(f)],cad

def test_all_pad_geometry_identity_via_bijection_and_conservative_envelope(tmp_path):
    b,inv,via,_=fixture(tmp_path)
    a=prove_all_pads(b,inv,via)
    assert a and a["pads"]==3 and a["via_count"]==1 and a["cad_gap"]>0

@pytest.mark.parametrize("kwargs",[
    {"custom_radius":10},
    {"missing_pad":True},
    {"nonflash":True},
    {"wrong_via":True},
])
def test_unsafe_or_incomplete_scope_not_proven(tmp_path,kwargs):
    b,inv,via,_=fixture(tmp_path,**kwargs)
    assert prove_all_pads(b,inv,via) is None

def test_mutated_cad_or_source_invalidates_binding(tmp_path):
    b,inv,via,cad=fixture(tmp_path)
    cad.write_text(cad.read_text(encoding="utf8")+" ",encoding="utf8")
    assert prove_all_pads(b,inv,via) is None


def test_standalone_cad_only_confirmation_has_no_fabricated_assembly_scope(tmp_path):
    from clearcam.dfm_kicad_cad import audit_cad,evidence_rows
    board,_,_,cad=fixture(tmp_path)
    for confirmed in (True,False):
        report=audit_cad(board,dict(confirmed_scope=confirmed,records=[],bom_only=[],standalone_cad=True),
                         cad,origin_mode="board",confirmed=confirmed)
        assert report["standalone_cad"] and report["enabled"] is confirmed
        assert not report["records"] and not report["bom_only"] and not report["design_pin_maps"]
        assert bool(report["design_smd_inventory"].get("all_pad_source")) is confirmed
        assert "未导入BOM或坐标" in evidence_rows(report)[0][8]


def test_standalone_dimensions_both_faces_and_stale_binding(tmp_path):
    from clearcam.dfm_kicad_cad import audit_cad
    from clearcam.dfm_pad_nominal import native_land_dimensions, inspect_component_pads
    from clearcam.dfm_focus import Snapshot
    board, _, _, path = fixture(tmp_path)
    report = audit_cad(board, dict(confirmed_scope=True, records=[], bom_only=[], standalone_cad=True),
                       path, origin_mode="board", confirmed=True)
    inv, snap = report["design_smd_inventory"], Snapshot(board)
    dims = native_land_dimensions(snap, inv)
    assert inspect_component_pads(snap, dims)["counts"] == {
        "nominal_envelope_area_agree": 2, "unsupported_or_missing_cad_size": 1}
    assert not report["design_pin_maps"]
    path.write_bytes(path.read_bytes() + b" ")
    assert native_land_dimensions(snap, inv) == []
