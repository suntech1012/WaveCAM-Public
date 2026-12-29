from clearcam.dfm_clause_checks import enrich_clause
from clearcam.dfm_company import Facts,Result,PENDING
from clearcam.model import Board,Layer,Flash,Aperture,Point,Draw
def profile():
 return {"schema":1,"source":"synthetic","values":dict(edge_trace_pad=.5,edge_copper=.3,wave_width=100,wave_thickness=2,wave_smt_height=4,wave_dip_height=20,wave_track=5)}
def test_board_copper_subcheck_not_full_pass():
 points=[(0,0),(10,0),(10,10),(0,10),(0,0)]
 lay=Layer("profile","板框",draws=[Draw(Point(*a),Point(*b),Aperture(1,"C",.01)) for a,b in zip(points,points[1:])])
 copper=Layer("copper","顶层线路",flashes=[Flash(Point(3,3),Aperture(2,"R",1,1))])
 item={"title":"核对禁布区与实际走线铜皮"}
 r=enrich_clause(item,Result(PENDING,"missing"),Board(layers=[lay,copper]),Facts(),profile(),{})
 assert r.status=="已实测·待补证据" and r.measured=="2.500 mm"
def test_wave_width_and_height_subcheck():
 item={"title":"核对波峰焊幅面和操作空间"}
 ev={"process":{"wave_loaded_width_mm":101},"coverage":{"components":True},"components":[{"mount":"SMT","side":"bottom","height":1.5}]}
 r=enrich_clause(item,Result(PENDING,"missing"),Board(),Facts(thickness_mm="1.6",wave_side="底层"),profile(),ev)
 assert r.status=="风险候选" and "101" in r.measured
