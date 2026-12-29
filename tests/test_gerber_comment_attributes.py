from clearcam.gerber import GerberParser
from clearcam.dfm_nominal import serious_warnings

BASE="%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,1*%\nD10*\nX010000Y020000D03*\nM02*\n"

def test_comment_file_attributes_equivalent_to_native():
 p=GerberParser()
 a=p.parse("G04 #@! TF.FilePolarity,Negative*\nG04 #@! TF.FileFunction,Soldermask,Top*\n"+BASE,"unknown.gbr")
 b=p.parse("%TF.FilePolarity,Negative*%\n%TF.FileFunction,Soldermask,Top*%\n"+BASE,"unknown.gbr")
 assert a.file_polarity==b.file_polarity=="negative"
 assert a.kind==b.kind=="顶层阻焊" and a.flashes==b.flashes
 assert a.negative is False

def test_comment_conflicts_do_not_choose_first():
 t="%TF.FilePolarity,Positive*%\nG04 #@! TF.FilePolarity,Negative*\n%TF.FileFunction,Copper,L1,Top*%\nG04 #@! TF.FileFunction,Soldermask,Top*\n"+BASE
 r=GerberParser().parse(t,"board.gbr")
 assert r.file_polarity=="unknown" and not r.file_function and serious_warnings(r)

def test_normal_comment_not_parsed_as_metadata():
 t="G04 explanatory text #@! TF.FilePolarity,Negative*\nG04 explanation TA.AperFunction,ComponentPad*\n"+BASE
 r=GerberParser().parse(t,"board.gts")
 assert not r.file_polarity and not r.flashes[0].aperture.pad_function

def test_object_and_aperture_comment_scope_and_delete():
 t="%FSLAX24Y24*%\n%MOMM*%\nG04 #@! TA.AperFunction,SMDPad,CuDef*\n%ADD10C,1*%\nG04 #@! TD.AperFunction*\n%ADD11C,1*%\nD10*\nG04 #@! TO.P,U1,1*\nG04 #@! TO.N,N1*\nX010000Y020000D03*\nG04 #@! TD*\nD11*\nX020000Y020000D03*\nM02*"
 a,b=GerberParser().parse(t,"board.gtl").flashes
 assert (a.aperture.pad_function,a.component_ref,a.pin_number,a.net_names)==("SMDPAD","U1","1",("N1",))
 assert not b.aperture.pad_function and not b.component_ref and not b.pin_number and not b.net_names


def test_grouped_native_tf_and_xnc_crlf():
 from clearcam.file_function import apply_file_function
 from clearcam.model import Layer
 a=GerberParser().parse("%TF.FilePolarity,Negative*TF.FileFunction,Soldermask,Top*%\n"+BASE,"board.gbr")
 assert a.file_polarity=="negative" and a.kind=="顶层阻焊"
 d=Layer("drill","钻孔")
 apply_file_function(d,";#@! TF.FileFunction,Plated,1,2,PTH\r\n;#@! TF.FilePolarity,Positive\r\n")
 assert d.drill_plated is True and d.drill_span==(1,2) and d.file_polarity=="positive"
