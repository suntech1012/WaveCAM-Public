from clearcam.model import Board,Layer,Point,Flash,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_cad_checks import locating_holes,smd_attributes,testpoint_attributes as measure_testpoint
from clearcam.dfm_electrical import electrical_clearance

def fixture():
    p1=Flash(Point(1,1),Aperture(1,"C",.8,pad_function="SMDPAD"),component_ref="R1",pin_number="1",net_names=("A",))
    p2=Flash(Point(2.5,1),Aperture(2,"C",.8,pad_function="SMDPAD"),component_ref="R1",pin_number="2",net_names=("B",))
    tp=Flash(Point(5,2),Aperture(3,"C",.9,pad_function="TESTPAD"))
    drill=Layer("holes","钻孔",flashes=[Flash(Point(4,4),Aperture(4,"C",1))],drill_plated=False)
    board=Board(layers=[Layer("top","顶层线路",flashes=[p1,p2,tp]),drill])
    e={"components":[{"ref":"R1","mount":"SMT","side":"top","pin_count":2}],
       "coverage":{"components":True,"cad_smd_pads":True,"cad_locating_holes":True,"cad_test_points":True},
       "cad_smd_pads":[{"ref":"R1","pin":str(i),"xy":[x,1],"side":"top","smd":True,"th":False,"via":False} for i,x in [(1,1),(2,2.5)]],
       "cad_locating_holes":[{"ref":"J1","xy":[4,4],"diameter_mm":1,"cad_layer":"drill","npth":True}],
       "cad_test_points":[{"side":"top","xy":[5,2],"cad_name":"TP1","test_point":True,"cad_footprint":True}]}
    return board,e

def test_cad_declared_matches_and_conflicts():
    b,e=fixture();s=Snapshot(b)
    assert locating_holes(b,e).status=="规则判定符合"
    assert smd_attributes(s,e).status=="规则判定符合"
    assert measure_testpoint(s,e).status=="规则判定符合"
    b.layers[1].drill_plated=True
    assert locating_holes(b,e).status=="风险候选"
    e["cad_smd_pads"][1]["via"]=True
    assert smd_attributes(s,e).status=="风险候选"
    e["cad_test_points"][0]["cad_name"]="P1"
    assert measure_testpoint(s,e).status=="风险候选"

def test_partial_or_wrong_identity_never_closes():
    b,e=fixture();s=Snapshot(b)
    e["cad_smd_pads"][1]["pin"]="3"
    assert smd_attributes(s,e).status=="已实测·待补证据"
    e["cad_test_points"][0]["xy"]=[5.1,2]
    assert measure_testpoint(s,e) is None
    e["cad_locating_holes"][0]["cad_layer"]="mechanical"
    assert locating_holes(b,e).status=="风险候选"

def test_electrical_actual_conservative_envelope_and_net_conflict():
    b,e=fixture();s=Snapshot(b)
    e["electrical_terminals"]=[
      {"id":"R1.1","ref":"R1","pin":"1","xy":[1,1],"side":"top","net":"A","size":[.8,.5],"rotation":0,"terminal_envelope_confirmed":True},
      {"id":"R1.2","ref":"R1","pin":"2","xy":[2.5,1],"side":"top","net":"B","size":[.8,.5],"rotation":0,"terminal_envelope_confirmed":True}]
    pair={"terminal":"R1.1","target":"R1.2","target_kind":"terminal","min_mm":.8,"limit_source":"synthetic approved rule","limit_confirmed":True}
    e["electrical_pairs"]=[pair]
    e["coverage"].update(electrical_terminals=True,electrical_pairs=True)
    r=electrical_clearance(s,e)
    assert r.status=="风险候选" and r.measured=="0.700 mm"
    pair["min_mm"]=.5
    assert electrical_clearance(s,e).status=="已实测·待补证据"
    e["electrical_terminals"][1]["net"]="C"
    assert electrical_clearance(s,e) is None
    e["electrical_terminals"][1]["net"]="B";pair["limit_confirmed"]=False
    assert electrical_clearance(s,e) is None

def test_electrical_terminal_to_body_and_missing_confirmed_geometry():
    b,e=fixture();s=Snapshot(b)
    e["components"].append({"ref":"J1","side":"top","mount":"DIP","xy":[3,1],"size":[1,1],"rotation":0,"conductive_body_confirmed":True,"body_envelope_confirmed":True})
    e["electrical_terminals"]=[{"id":"R1.1","ref":"R1","pin":"1","xy":[1,1],"side":"top","net":"A","size":[.8,.5],"rotation":0,"terminal_envelope_confirmed":True}]
    e["electrical_pairs"]=[{"terminal":"R1.1","target":"J1","target_kind":"body","min_mm":1.2,"limit_source":"synthetic approved rule","limit_confirmed":True}]
    r=electrical_clearance(s,e)
    assert r.status=="风险候选" and r.measured=="1.100 mm"
    e["components"][1]["body_envelope_confirmed"]=False
    assert electrical_clearance(s,e) is None
