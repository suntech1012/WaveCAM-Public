import pytest
from clearcam.excellon import parse_excellon_text
from clearcam.dfm_drill_report import plating,review_drills
from clearcam.model import Board

GEN="; #@! TF.GenerationSoftware,Kicad,Pcbnew,10.0.0"
MIX="; #@! TF.FileFunction,MixedPlating,1,4"
P="; #@! TA.AperFunction,Plated,PTH,ViaDrill"
N="; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill"
TOOLS=[P,"T1C0.300",N,"T2C2.200"]
BODY=["%","G90","G05","T1","X1.0Y2.0","T2","X3.0Y4.0","M30"]

def parse(tools=TOOLS,role=MIX,gen=GEN,body=BODY):
 return parse_excellon_text("\n".join(["M48",gen,role,"METRIC",*tools,*body]),"sample.drl")

def test_mixed_kiCad_native_tools():
 l=parse()
 assert l.native_drill_dialect=="kicad_mixed"
 assert l.drill_plated is None and l.drill_span==(1,4) and l.drill_depth=="through"
 assert [plating(l,f) for f in l.flashes]==[True,False]
 assert l.native_drill_function=={1:"via",2:"component"}
 a,b=review_drills(Board(layers=[l]))
 assert [a.drill_plated,b.drill_plated]==[True,False] and sum(len(x.flashes) for x in (a,b))==2
 assert a.file_function==l.file_function

def test_single_standard_spaced_file_attribute():
 l=parse(role="; #@! TF.FileFunction,Plated,1,2,PTH",tools=[P,"T1C0.300"],body=["%","T1","X1.0Y2.0","M30"])
 assert l.drill_plated is True and l.drill_span==(1,2) and plating(l,l.flashes[0]) is True

def test_unspaced_file_attribute_still_supported():
 l=parse(role=";#@! TF.FileFunction,NonPlated,1,2,NPTH",tools=[N,"T1C1.000"],body=["%","T1","X1.0Y2.0","M30"])
 assert l.drill_plated is False and plating(l,l.flashes[0]) is False

def test_not_assume_unknown_mixed_dialect():
 l=parse(gen="; #@! TF.GenerationSoftware,Other,CAM,1")
 assert not l.native_drill_plating and all(plating(l,f) is None for f in l.flashes)

def test_missing_tag_preserves_unknown_in_split():
 l=parse(tools=[P,"T1C0.300","T2C2.200"])
 assert [plating(l,f) for f in l.flashes]==[True,None]
 parts=review_drills(Board(layers=[l]))
 assert len(parts)==2 and sum(len(x.flashes) for x in parts)==2
 assert parts[-1].drill_plated is None

def test_tag_must_immediately_precede_tool():
 l=parse(tools=[P,"; other comment","T1C0.300",N,"T2C2.200"])
 assert [plating(l,f) for f in l.flashes]==[None,False]

def test_consecutive_conflicting_attr_not_adopted():
 l=parse(tools=[P,N,"T1C0.300",N,"T2C2.200"])
 assert plating(l,l.flashes[0]) is None

def test_duplicate_tool_identity_not_trusted():
 l=parse(tools=TOOLS+[N,"T1C0.300"])
 assert l.native_drill_plating[1] is None

def test_redefined_tool_in_body_not_trusted():
 l=parse(body=["%","T1C0.300","T1","X1.0Y2.0","T2","X3.0Y4.0","M30"])
 assert l.native_drill_plating[1] is None

def test_single_file_tool_conflict_not_fallback():
 l=parse(role="; #@! TF.FileFunction,Plated,1,2,PTH")
 assert l.drill_plated is True and plating(l,l.flashes[1]) is None

def test_conflicting_external_report_not_fallback():
 l=parse();l.reported_drill_plating={1:False,2:False}
 assert [plating(l,f) for f in l.flashes]==[None,False]
 assert sum(len(x.flashes) for x in review_drills(Board(layers=[l])))==2

def test_bad_mixed_span_not_adopted():
 l=parse(role="; #@! TF.FileFunction,MixedPlating,4,1")
 assert l.drill_span is None and all(plating(l,f) is None for f in l.flashes)
