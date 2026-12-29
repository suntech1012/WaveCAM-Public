from clearcam.gerber import GerberParser
from clearcam.model import Board
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_pinmap import x2_pad_map,small_pad_symmetry

def parse(text,name="copper.gtl"):
    return GerberParser().parse("%FSLAX24Y24*%%MOMM*%"+text+"M02*",name)

def test_x2_pin_scope_toggling_and_modal_flash():
    l=parse("%TA.AperFunction,SMDPad,CuDef*%%ADD10R,1X0.5*%%TD*%D10*%TO.P,R1,1*%%TO.N,N1*%X10000Y10000D03*%TO.P,R1,2*%X30000Y10000D03*%TD.P*%X50000Y10000D03*%TD*%X70000Y10000D03*")
    assert [(f.component_ref,f.pin_number) for f in l.flashes]==[("R1","1"),("R1","2"),("",""),("","")]
    assert l.flashes[1].net_names==("N1",) and not l.flashes[-1].net_names
    assert all(f.aperture.pad_function=="SMDPAD" for f in l.flashes)

def test_x2_auto_mapping_requires_complete_roles_and_two_faces():
    top=parse("%TA.AperFunction,SMDPad,CuDef*%%ADD10R,1X0.5*%%TD*%D10*%TO.P,R1,1*%X10000Y10000D03*%TO.P,R1,2*%X30000Y10000D03*")
    bot=parse("%TA.AperFunction,ViaPad*%%ADD10C,0.5*%%TD*%D10*X90000Y90000D03*","copper.gbl")
    ev={"components":[{"ref":"R1","xy":[2,1],"mount":"SMT","side":"top","small_two_terminal":True}],"coverage":{"components":True}}
    snap=Snapshot(Board(layers=[top,bot]))
    pads,ok=x2_pad_map(snap,ev)
    assert len(pads)==2 and ok
    ev["smd_pads"]=pads;ev["coverage"]["smd_pads"]=ok
    assert small_pad_symmetry(snap,ev).status=="规则判定符合"
    assert not x2_pad_map(Snapshot(Board(layers=[top])),ev)[1]

def test_x2_conflicting_component_reference_drops_pin_identity():
    l=parse("%TA.AperFunction,SMDPad*%%ADD10C,0.8*%%TD*%D10*%TO.C,R2*%%TO.P,R1,1*%X10000Y10000D03*")
    assert not l.flashes[0].component_ref

def test_x2_unknown_pin_count_keeps_partial_mapping():
    top=parse("%TA.AperFunction,SMDPad*%%ADD10C,1*%%TD*%D10*%TO.P,U1,1*%X10000Y10000D03*")
    bot=parse("%TA.AperFunction,ViaPad*%%ADD10C,0.5*%%TD*%D10*X90000Y90000D03*","copper.gbl")
    ev={"components":[{"ref":"U1","mount":"SMT","side":"top"}],"coverage":{"components":True}}
    pads,ok=x2_pad_map(Snapshot(Board(layers=[top,bot])),ev)
    assert len(pads)==1 and not ok
    ev["components"][0]["pin_count"]=2
    assert not x2_pad_map(Snapshot(Board(layers=[top,bot])),ev)[1]
