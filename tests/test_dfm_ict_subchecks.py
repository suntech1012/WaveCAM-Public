from clearcam.dfm_ict_subchecks import ict_subchecks
from clearcam.dfm_focus import Snapshot
from clearcam.model import Board
T=dict(ict_weak_mm=1,ict_power_mm=1.2,ict_tiny_mm=.8,ict_pitch_mm=2.54,ict_edge_mm=3,ict_height_low=3,ict_height_mid=6,ict_gap_low=.5,ict_gap_mid=1.5,ict_gap_high=4.5,ict_sensitive_add=1,ict_bga_add=3.5)
def test_height_tiers_and_pitch():
 ev={"coverage":{"components":True,"test_points":True},"test_points":[dict(xy=[1,1],side="top",diameter=1,role="weak"),dict(xy=[3,1],side="top",shape="square",size_mm=1.2,role="power")],"components":[dict(xy=[1,3],side="top",size=[1,1],rotation=0,family="resistor",height=5,mount="SMT")]}
 x=ict_subchecks(Snapshot(Board()),ev,T)
 assert x["pitch"]==2 and any("中心间距" in r for _,r in x["violations"])
 assert any("器件净距" in r for _,r in x["violations"])
