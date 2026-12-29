from clearcam.model import Board,Layer,Aperture,Point,Flash
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_wave_spacing import wave_spacing,connector_spacing,smt_spacing,SPACING_KEYS
from clearcam.dfm_clause_checks import enrich_clause
from clearcam.dfm_company import Facts,Result,PENDING

def limits():
    d={k:1 for k in SPACING_KEYS}
    d.update(smt_same=.2,smt_mixed_height_factor=.1,smt_manual=1.3,connector_recommended=2)
    return d

def fixture(space=1.2):
    parts=[dict(ref="R1",side="bottom",xy=[1,1],size=[1,1],mount="SMT",family="resistor",material="A",height=1,wave_class="CHIP_0603",assembly_method="machine"),
           dict(ref="R2",side="bottom",xy=[1+space,1],size=[1,1],mount="SMT",family="resistor",material="A",height=1,wave_class="CHIP_0603",assembly_method="machine")]
    b=Board(layers=[Layer("cu","底层线路",flashes=[Flash(Point(*x["xy"]),Aperture(i+1,"R",.5,.5)) for i,x in enumerate(parts)])])
    ev={"components":parts,"smd_pads":[dict(ref=x["ref"],side="bottom",xy=x["xy"],pin="1") for x in parts],"coverage":{"components":True,"smd_pads":True}}
    return b,ev

def test_same_type_wave_pads_and_bodies():
    b,e=fixture()
    r=wave_spacing(Snapshot(b),e,limits(),"bottom")
    assert r.status=="风险候选" and "0.700" in r.measured and "0.200" in r.measured

def test_clear_spacing_not_full_clause_pass():
    b,e=fixture(5)
    r=wave_spacing(Snapshot(b),e,limits(),"bottom")
    assert r.status=="已实测·待补证据" and "4.500" in r.measured

def test_mixed_exact_classes():
    b,e=fixture();e["components"][1]["wave_class"]="SOT"
    r=wave_spacing(Snapshot(b),e,limits(),"bottom",mixed=True)
    assert r.status=="风险候选" and "表7" in r.note

def test_unknown_package_no_false_verdict():
    b,e=fixture();e["components"][1].pop("wave_class")
    assert wave_spacing(Snapshot(b),e,limits(),"bottom") is None

def test_explicit_manual_and_connector():
    b,e=fixture(2)
    e["components"][0]["assembly_method"]="manual"
    assert smt_spacing(e,limits()).status=="风险候选"
    e["components"][0]["family"]="connector";e["components"][0]["mount"]="DIP"
    r=connector_spacing(e,2)
    assert r.status=="已实测·待补证据" and "1.000" in r.measured

def test_original_clause_integration():
    b,e=fixture();r=enrich_clause({"title":"核对同类器件之间的间距"},Result(PENDING,"missing"),b,Facts(wave_side="底层"),{"source":"synthetic","values":limits()},e)
    assert r.status=="风险候选" and "焊盘" in r.measured

def test_same_and_mixed_populations_do_not_leak():
    b,e=fixture()
    assert smt_spacing(e,limits(),"same") is not None
    assert smt_spacing(e,limits(),"mixed") is None
    e["components"][1].update(material="B",family="diode")
    assert smt_spacing(e,limits(),"same") is None
    assert smt_spacing(e,limits(),"mixed") is not None
