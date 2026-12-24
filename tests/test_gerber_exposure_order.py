"""Native order, polarity, and non-manufacturing array checks (synthetic)."""
from PySide6.QtCore import QPointF, QSize
import pytest

from clearcam.gerber import GerberParser, parse_gerber
from clearcam.model import Aperture, Board, Flash, Layer, Point
from clearcam.panelize import PanelParams, build_panel, export_panel, write_gerber
from clearcam.project import load_directory
from clearcam.render import LayerRenderer

_HDR = "%FSLAX36Y36*%\n%MOMM*%\n%ADD10C,.2*%\n%ADD11C,.8*%\nG01*\n"
_MIXED = (
    "%LPD*%\nD10*\nX2000000Y4000000D02*\nX8000000Y4000000D01*\n"
    "%LPC*%\nG36*\nX4000000Y3000000D02*\nX6000000Y3000000D01*\n"
    "X6000000Y5000000D01*\nX4000000Y5000000D01*\nX4000000Y3000000D01*\nG37*\n"
    "%LPD*%\nD11*\nX5000000Y4000000D03*\n"
)
_PROFILE = (
    "%FSLAX36Y36*%\n%MOMM*%\n%TF.FileFunction,Profile,NP*%\n%ADD10C,.1*%\n"
    "D10*\nX0Y0D02*\nX40000000Y0D01*\nX40000000Y30000000D01*\n"
    "X0Y30000000D01*\nX0Y0D01*\nM02*\n"
)


def _mask_at(layer, points):
    w = max(p[0] for p in points)+2
    h = max(p[1] for p in points)+2
    s = 32
    offset = QPointF(0,h*s)
    im,_ = LayerRenderer().layer_image(layer,QSize(round(w*s),round(h*s)),s,offset,sim=True)
    return [im.pixelColor(round(x*s),round(offset.y()-y*s)).alpha() >= 200 for x,y in points]


def test_native_dark_restores_pad_after_clear_and_survives_raw_writer(tmp_path):
    source=GerberParser().parse(_HDR+_MIXED+"M02*","UT.GTL")
    assert source.native_paint_order==bytes([0,2,1])
    points = [(2.5,4),(4.2,4),(5,4),(5,4.6),(7,4)]
    assert _mask_at(source,points)==[True,False,True,False,True]
    path=tmp_path/"copper_top.gbr"
    write_gerber(source,path)
    raw=path.read_text("ascii")
    assert raw.index("D01*") < raw.index("%LPC*%") < raw.index("G37*") < raw.index("D03*")
    reread=parse_gerber(path)
    assert reread.native_paint_order==source.native_paint_order
    assert _mask_at(reread,points)==_mask_at(source,points)
    simple=GerberParser().parse(_HDR+"D10*\nX5000000Y4000000D03*\nM02*","UT.GTL")
    assert simple.native_paint_order is None


def test_sr_expands_each_native_operation_in_the_correct_order(tmp_path):
    source=GerberParser().parse(_HDR+"%SRX2Y1I12J0*%\n"+_MIXED+"%SR*%\nM02*","UT.GTL")
    expected=bytes([0,0,2,2,1,1])
    assert source.native_paint_order==expected
    path=tmp_path/"copper_top.gbr"
    write_gerber(source,path)
    reimport = parse_gerber(path)
    assert reimport.native_paint_order == expected
    assert _mask_at(reimport,[(4.2,4),(5,4),(16.2,4),(17,4)])==[False,True,False,True]


def test_mirroring_and_array_reference_do_not_reorder_exposures_or_create_toolpaths(tmp_path):
    copper_top=GerberParser().parse(_HDR+_MIXED+"M02*","UT.GTL")
    copper_bot=GerberParser().parse(_HDR+_MIXED.replace("Y4000000","Y4100000")+"M02*","UT.GBL")
    outline=GerberParser().parse(_PROFILE,"UT.GKO")
    drill=Layer("UT.drl","钻孔",flashes=[Flash(Point(7,7),Aperture(1,"C",.7))])
    board=Board("synthetic",[copper_top,copper_bot,outline,drill])
    reference=build_panel(board, PanelParams(separation="none",alternate="flip_x",rows=1))
    assert reference.plan.array_reference_only
    assert next(l for l in reference.board.layers if l.name=="panel_reference_envelope").kind == "其他"
    banned_names={"panel_outline","panel_route","panel_vcut","panel_drill"}
    assert banned_names.isdisjoint(l.name for l in reference.board.layers)
    written=export_panel(reference,tmp_path)
    assert banned_names.isdisjoint(p.stem for p in written)
    for p in written:
        if p.suffix==".gbr":
            assert "%TF.FileFunction,Profile" not in p.read_text("ascii")
    frame=tmp_path/"panel_reference_envelope.gbr"
    assert "%TF.FileFunction,Other,ArrayReferenceEnvelope" in frame.read_text("ascii")
    assert (tmp_path/"CAM_REVIEW.md").read_text("utf-8-sig").startswith(
        "仅图层阵列参考，不含分板刀路，不可用于生产。")
    rt=load_directory(tmp_path)
    assert len(rt.layers)==len(reference.board.layers)
    assert next(l for l in rt.layers if l.name==frame.name).kind=="其他"
    assert sum(len(l.flashes) for l in rt.layers if l.kind=="钻孔")==2
    for kind in ("顶层线路","底层线路"):
        layer=next(l for l in rt.layers if l.kind==kind)
        assert layer.native_paint_order==bytes([0,2,1,0,2,1])
        # Reach the restored copper and a point in the surrounding clear cut
        # on both the original orientation and the mirrored neighboring cell.
        fx,fy=layer.flashes[0].center.x,layer.flashes[0].center.y
        gx,gy=layer.flashes[1].center.x,layer.flashes[1].center.y
        assert _mask_at(layer,[(fx,fy),(fx+.65,fy),(gx,gy),(gx+.65,gy)])==[True,False,True,False]


def test_unknown_or_inconsistent_mixed_order_refuses_to_export(tmp_path):
    mixed=GerberParser().parse(_HDR+_MIXED+"M02*","UT.GTL")
    path=tmp_path/"safe_missing_output.gbr"
    for unsafe in (None,bytes([0,0,0])):
        mixed.native_paint_order=unsafe
        with pytest.raises(ValueError,match="原始光绘顺序"):
            write_gerber(mixed,path)
        assert not path.exists()


def test_negative_image_is_not_ordinary_local_clear(tmp_path):
    neg=GerberParser().parse(_HDR+"%IPNEG*%\nD10*\nX3000000Y3000000D03*\nM02*","UT.GTL")
    assert neg.negative and neg.native_paint_order is None
    board=Board("negative",[neg,GerberParser().parse(_PROFILE,"UT.GKO")])
    with pytest.raises(ValueError,match="负片"):
        export_panel(build_panel(board,PanelParams()),tmp_path)
    assert not list(tmp_path.iterdir())
