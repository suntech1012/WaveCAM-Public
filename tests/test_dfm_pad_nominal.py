import math
import pytest
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_pad_nominal import inspect_component_pads,measure_component_pads,_cad_shape
from clearcam.dfm_kicad_cad import read_kicad
from clearcam.dfm_full import enrich_review
from clearcam.dfm_company import Facts,Result

def board(role="SMDPAD",w=2,h=1):
    return Board(layers=[Layer("top","顶层线路",flashes=[
        Flash(Point(2,3),Aperture(10,"R",w,h,pad_function=role),component_ref="R1",pin_number="1"),
        Flash(Point(5,6),Aperture(11,"C",.3,pad_function="VIAPAD"))])])

def maps(shape="rect",dims=None):
    return [dict(pins=[dict(ref="R1",pin="1",side="top",xy=[2,3],cad_xy=[2,3],
              cad_shape=shape,cad_size_mm=dims or [2,1],cad_rratio=.25)])]

def test_gerber_only_ordinary_pads_measured_not_vias_or_pass():
    sn=Snapshot(board())
    a=inspect_component_pads(sn)
    assert len(a["records"])==1
    p=a["records"][0]
    assert p["short_mm"]==1 and p["long_mm"]==2 and p["area_mm2"]==2
    assert measure_component_pads(sn).status=="已实测·待补证据"
    assert measure_component_pads(Snapshot(board("VIAPAD"))) is None

def test_cad_envelope_area_agree_remains_pending():
    sn=Snapshot(board());a=inspect_component_pads(sn,maps())
    assert a["counts"]=={"nominal_envelope_area_agree":1}
    assert measure_component_pads(sn,maps()).status=="已实测·待补证据"

def test_actual_nominal_difference_candidate_not_physical_rejection():
    r=measure_component_pads(Snapshot(board(w=1.8)),maps())
    assert r.status=="风险候选"

@pytest.mark.parametrize("shape",["custom","trapezoid","unknown"])
def test_unsupported_cad_shape_not_guessed(shape):
    assert inspect_component_pads(Snapshot(board()),maps(shape))["counts"]=={"unsupported_or_missing_cad_size":1}

def test_area_formulas():
    assert _cad_shape(dict(cad_shape="circle",cad_size_mm=[2,2]))==(2,2,math.pi)
    assert _cad_shape(dict(cad_shape="oval",cad_size_mm=[1,2]))==(1,2,1+math.pi/4)
    assert _cad_shape(dict(cad_shape="roundrect",cad_size_mm=[1,2],cad_rratio=.25))[2]==pytest.approx(2-(4-math.pi)*.25**2)

def test_read_native_size_optional(tmp_path):
    p=tmp_path/"board.kicad_pcb"
    p.write_text('(kicad_pcb (version 20260206) (footprint "R:demo" (layer "F.Cu") (at 2 3) (property "Reference" "R1") (attr smd) (pad "1" smd roundrect (at 0 0 90) (size 2 1) (roundrect_rratio 0.25) (layers "F.Cu"))))',encoding="utf8")
    a=read_kicad(p)["footprints"][0]["pads"][0]
    assert a["size_mm"]==[2,1] and a["rratio"]==.25 and a["rotation_raw"]==90

def test_exact_rule_direct_nominal_not_actual_leads():
    row=(dict(id="4.16.2",title="核对普通焊盘尺寸、形状和引脚匹配",scope="有器件焊盘",check="",evidence="实际引脚"),Result("待补证据","test"))
    a=enrich_review(board(),[row],Facts(),native_pin_maps=maps())
    assert a[0][1].status=="已实测·待补证据" and "最小短边" in a[0][1].measured
