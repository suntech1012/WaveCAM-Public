from clearcam.dfm_silk_mask import mask_expansion,silk_strokes
from clearcam.dfm_focus import Snapshot
from clearcam.model import Board,Layer,Point,Aperture,Flash,Draw
def test_nominal_mask_margin_and_stroke():
 b=Board(layers=[Layer("top-cu","顶层线路",flashes=[Flash(Point(2,2),Aperture(1,"R",1,1))]),
 Layer("top-mask","顶层阻焊",file_polarity="negative",flashes=[Flash(Point(2,2),Aperture(2,"R",1.2,1.2))]),
 Layer("top-silk","顶层丝印",draws=[Draw(Point(3,3),Point(4,3),Aperture(3,"C",.15))])])
 snap=Snapshot(b);vals,n=mask_expansion(snap,{})
 assert len(vals)==1 and abs(vals[0][0]-.1)<1e-8 and not vals[0][3]
 vals,n=mask_expansion(snap,{"smd_pads":[{"xy":[2,2],"side":"top","ordinary":True}]})
 assert vals[0][3]
 assert silk_strokes(snap)[0][0][0]==.15
