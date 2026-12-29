"""Panel X2 fabrication metadata must not silently rename physical layers."""
from pathlib import Path
import pytest
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point
from clearcam.panelize import PanelParams, build_panel, export_panel
from clearcam.project import load_directory

PEN = Aperture(10, "C", 0.15)

def _board(levels, drill_span=None):
    profile = [Point(0,0), Point(20,0), Point(20,20), Point(0,20)]
    layers = [Layer("edge.gko", "板框", draws=[Draw(a,b,PEN) for a,b in zip(profile,profile[1:]+profile[:1])])]
    for i, (kind, level) in enumerate(levels):
        layers.append(Layer(f"copper{i}.gbr",kind,copper_level=level,
            flashes=[Flash(Point(3+i,5),PEN)]))
    if drill_span:
        layers.append(Layer("p.drl","钻孔", drill_plated=True,
            drill_depth="through",drill_span=drill_span,flashes=[Flash(Point(4,5),PEN)]))
    return Board("stack test",layers)

def _params(**kw):
    return PanelParams(cols=2,rows=1,separation="vcut",**kw)

def test_explicit_out_of_order_copper_levels_keep_their_physical_identity(tmp_path):
    top,inner,bottom = "顶层线路","内层线路","底层线路"
    b = _board([(bottom,4),(inner,3),(top,1),(inner,2)],(1,4))
    r = build_panel(b,_params())
    paths = export_panel(r,tmp_path)
    rt=load_directory(tmp_path)
    by_level={l.copper_level:l for l in rt.layers if l.copper_level is not None}
    assert list(sorted(by_level))==[1,2,3,4]
    expected = {l.copper_level:l for l in r.board.layers if l.copper_level is not None}
    for level,l in by_level.items():
        assert l.kind==expected[level].kind
        assert sorted((round(f.center.x,6),round(f.center.y,6)) for f in l.flashes)==sorted((round(f.center.x,6),round(f.center.y,6)) for f in expected[level].flashes)
    generated=next(l for l in rt.layers if l.name=="panel_drill.drl")
    assert generated.drill_span==(1,4)
    assert generated.drill_plated is False

@pytest.mark.parametrize("levels,span",[
 ([( "顶层线路", 1), ("内层线路", 2), ("底层线路", 8)],(1,8)),
 ([( "顶层线路", 1), ("内层线路", 2), ("内层线路", 2), ("底层线路", 4)],None),
 ([( "顶层线路", 2), ("底层线路", 1)],None),
 ([( "顶层线路", 1), ("内层线路", None), ("底层线路", 3)],None),
 ([( "顶层线路", 1), ("底层线路", 2)],(1,4)),
])
def test_declared_missing_conflicting_or_drill_mismatched_stack_blocked(tmp_path,levels,span):
    r=build_panel(_board(levels,span),_params())
    assert r.plan.export_block_reason
    assert "铜层" in r.plan.export_block_reason or "跨度" in r.plan.export_block_reason
    with pytest.raises(ValueError):
        export_panel(r,tmp_path)
    assert list(tmp_path.iterdir())==[]

def test_panel_dialog_disables_export_for_explicit_missing_layers():
    from unittest.mock import patch
    from PySide6.QtWidgets import QApplication
    from clearcam import main_window
    app = QApplication.instance() or QApplication([])
    with patch.object(main_window,"_settings") as settings:
        settings.return_value.value.side_effect=lambda key,default,**kw: default
        window=main_window.MainWindow()
        dialog=None
        try:
            window.set_board(_board([("顶层线路",1),("内层线路",2),("底层线路",8)]))
            dialog=main_window.PanelizeDialog(window)
            dialog.show()
            app.processEvents()
            assert dialog.schematic.plan is not None
            assert not dialog.export_btn.isEnabled()
            assert "铜层" in dialog.export_note.text()
            assert "铜层" in dialog._export_reason(dialog.schematic.plan)
        finally:
            if dialog is not None:
                dialog.reject()
            window.close()
            app.processEvents()
