from clearcam.dfm_grip import grip_clearance
from clearcam.dfm_focus import Snapshot
from clearcam.model import Board,Layer,Aperture,Draw,Point

def fixture():
    p=[Point(0,0),Point(20,0),Point(20,20),Point(0,20)]
    lines=[Draw(a,b,Aperture(1,"C",.1)) for a,b in zip(p,p[1:]+p[:1])]
    l=Layer("profile","板框",draws=lines,file_function=("profile",))
    b=Board(layers=[l])
    e={"components":[{"ref":"R1","side":"top","mount":"SMT","xy":[10,8],"size":[2,2],"rotation":0}],
       "process":{"grip_edges":[[[0,0],[20,0]]],"track_without_rail":True},
       "coverage":{"components":True,"component_envelopes":True,"grip_edges":True}}
    return b,e

def test_confirmed_envelope_and_grip_edges():
    b,e=fixture();s=Snapshot(b)
    r=grip_clearance(s,b,e,5)
    assert r.status=="规则判定符合" and r.measured=="7.000 mm"
    assert grip_clearance(s,b,e,5,track=True).status=="规则判定符合"
    e["coverage"]["component_envelopes"]=False
    assert grip_clearance(s,b,e,5).status=="已实测·待补证据"
    e["components"][0]["xy"]=[10,3]
    assert grip_clearance(s,b,e,5).status=="风险候选"

def test_no_inferred_clamping_edge_and_no_false_boundary():
    b,e=fixture();s=Snapshot(b)
    e["process"]["grip_edges"]=[[[0,1],[20,1]]]
    assert grip_clearance(s,b,e,5) is None
    e["process"]["grip_edges"]=[[[0,0],[20,0]]]
    b.layers[0].file_function=()
    assert grip_clearance(Snapshot(b),b,e,5).status=="已实测·待补证据"
    e["process"]["track_without_rail"]=False
    assert grip_clearance(s,b,e,5,track=True) is None
