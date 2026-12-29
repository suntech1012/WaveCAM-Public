from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_company import Facts
from clearcam.dfm_direct_geometry import PASS,FAIL,UNKNOWN,NA
from clearcam.dfm_dip_dense import dense_review,MEASURED,analyze_groups
PROFILE={"thresholds":{"bridge_pitch":2.5}}
def fixture(points=((5,5),(7,5),(9,5),(5,10),(7,10),(9,10))):
    a=Aperture(10,"C",.6)
    d=Layer("Drill","钻孔",drill_depth="through",drill_span=(1,2),drill_plated=True,file_function=("plated","1","2","pth"),flashes=[Flash(Point(*p),a) for p in points])
    cu=Aperture(11,"C",1.2)
    b=Board(layers=[d,Layer("b","底层线路",file_function=("copper","l2","bot"),file_polarity="positive",flashes=[Flash(Point(*p),cu) for p in points]+[Flash(Point(3,5),cu)])],reported_job={"revision":"R1"})
    e={"board_revision":"R1","coverage":{"components":True,"cad_hole_connections":True},
       "components":[{"ref":"U1","mount":"DIP","side":"top","physical_lead_ids":[str(i) for i in range(len(points))]}],
       "cad_hole_connections":[{"kind":"lead","ref":"U1","lead_id":str(i),"xy":list(p),"diameter_mm":.6} for i,p in enumerate(points)],
       "process":{"wire_end_ids":[],"wave_direction_deg":0,"wave_direction_confirmed":True,"wave_direction_frame":"board_top_xy",
                 "wave_allowed_axis_angles_deg":[0],"wave_axis_tolerance_deg":5,"wave_axis_limit_source":"approved fixture","wave_axis_limit_confirmed":True,
                 "solder_thieves":[{"ref":"U1","side":"bottom","xy":[3,5]}]}}
    return b,e
def states(b,e=None,f=None):return [r.status for r in dense_review(b,PROFILE,e,facts=f)]
def test_dense_same_part_verified_and_axis_wave_relation():
    b,e=fixture();f=Facts(wave_side="底层")
    rows=dense_review(b,PROFILE,e,facts=f)
    assert [r.status for r in rows]==[MEASURED,MEASURED,MEASURED,PASS,MEASURED]
    assert "2.000000" in rows[1].measured and "0.00" in rows[3].measured and "2.000" in rows[4].measured
    e["process"]["wave_direction_deg"]=90
    assert states(b,e,f)[3]==FAIL
def test_no_confirmed_direction_or_limits():
    b,e=fixture();f=Facts(wave_side="底层")
    e["process"]["wave_direction_confirmed"]=False
    assert states(b,e,f)==[MEASURED,MEASURED,MEASURED,UNKNOWN,UNKNOWN]
    e["process"]["wave_direction_confirmed"]=True;e["process"]["wave_axis_limit_confirmed"]=False
    assert states(b,e,f)[3]==MEASURED
    assert states(b,e,Facts(wave_side="无"))[-2:]==[NA,NA]
def test_ambiguous_crossed_grid_axis_stays_open():
    b,e=fixture(((5,5),(7,5),(5,7),(7,7)))
    assert states(b,e,Facts(wave_side="底层"))[:4]==[MEASURED,MEASURED,UNKNOWN,UNKNOWN]
def test_unknown_ref_partial_lead_list_and_revision_never_pass():
    b,e=fixture()
    assert states(b)==[UNKNOWN]*5
    e["cad_hole_connections"].pop()
    assert states(b,e)==[UNKNOWN]*5
    b,e=fixture();e["board_revision"]="R2"
    assert states(b,e)==[UNKNOWN]*5
def test_independent_parts_not_combined_into_dense_dip():
    dense,skipped=analyze_groups([("A","top",[(0,0),(8,0)]),("B","top",[(1,0),(9,0)])],2.5)
    assert dense==[] and skipped==0
