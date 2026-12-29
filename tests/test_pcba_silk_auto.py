from clearcam.dfm_full import enrich_review
from clearcam.dfm_company import Facts,Result,PENDING
from clearcam.model import Board,Layer,Flash,Point,Aperture,Draw

def fixture(polarity):
 layers=[]
 for face in ("顶层","底层"):
  layers.extend([Layer(face+"铜",face+"线路",flashes=[Flash(Point(3,3),Aperture(1,"R",1,1))]),
                 Layer(face+"开窗",face+"阻焊",file_polarity=polarity,flashes=[Flash(Point(3,3),Aperture(2,"R",1.2,1.2))]),
                 Layer(face+"丝印",face+"丝印",draws=[Draw(Point(1,5),Point(5,5),Aperture(3,"C",.1))])])
 return Board(layers=layers)

def test_auto_gerber_silk_requires_opening_proof():
 row=(dict(title="核对丝印是否覆盖焊盘",check="silk",scope="有丝印及同面焊盘",evidence="fixture"),Result(PENDING,"fixture"))
 assert enrich_review(fixture("negative"),[row],Facts(),silk_limit=.075)[0][1].status=="规则判定符合"
 assert enrich_review(fixture(""),[row],Facts(),silk_limit=.075)[0][1].status=="已实测·待补证据"
 assert enrich_review(fixture(""),[row],Facts(process=(("mask_openings",True),)),silk_limit=.075)[0][1].status=="规则判定符合"
 b=fixture("negative");b.layers[-1].warnings.append("fixture incomplete")
 assert enrich_review(b,[row],Facts(),silk_limit=.075)[0][1].status!="规则判定符合"
