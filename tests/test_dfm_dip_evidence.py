from clearcam.dfm_focus import review_focus,OK,RISK,MEASURED
from clearcam.model import Board,Layer,Flash,Point,Aperture
from test_dfm_focus import profile

def pcb():
 return Board(layers=[Layer("drill","钻孔",flashes=[Flash(Point(2,2),Aperture(1,"C",1.2)),Flash(Point(4,4),Aperture(2,"C",.3))])])
def evidence():
 return {"coverage":{"holes":True,"finished_holes":True},"holes":[{"xy":[2,2],"role":"dip","ref":"J1","finished_size":[1.2,1.2],"pin":{"shape":"round","d":1.0}},{"xy":[4,4],"role":"via"}]}
def test_finish_size_and_complete_roles_required():
 data=evidence()
 assert review_focus(pcb(),profile(),data)[10].status==OK
 data["holes"][0].pop("finished_size")
 assert review_focus(pcb(),profile(),data)[10].status==MEASURED
 data=evidence();data["holes"].pop()
 assert review_focus(pcb(),profile(),data)[10].status==MEASURED
 data=evidence();data["holes"][0]["finished_size"]=[.95,.95]
 assert review_focus(pcb(),profile(),data)[10].status==RISK
