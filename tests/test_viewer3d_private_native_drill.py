import os
from pathlib import Path
import pytest
from clearcam.archive import load_archive
from clearcam.panelize import build_panel
from clearcam.panelplan import PanelParams
from clearcam.viewer3d_geometry import board_geometry,job_thickness
from clearcam.viewer3d_assembly import bind_panel_reference

@pytest.mark.parametrize('mode',['none','turn_x'])
def test_public_rp_native_split_preserves_original_proof(mode):
    gerber=os.environ.get('WAVECAM_PUBLIC_RP2040_GERBER')
    package=os.environ.get('SOP_WAVECAM_PUBLIC_REFERENCE')
    if not gerber or not package:
        pytest.skip('Public pinned sources not configured')
    board=load_archive(Path(gerber))
    t=job_thickness(board)
    assert t and t.value==1.6
    single=board_geometry(board,t)
    assert single['through_count']==141
    result=build_panel(board,PanelParams(cols=2,rows=2,contour_route=True,alternate=mode))
    assert result.plan.route_proof and not result.plan.export_block_reason
    solid=board_geometry(board,t,result)
    assert solid['through_count']==696
    mapped=bind_panel_reference(dict(board=solid,views={},models=[],smt_models=[],smt_assets={},production_approved=False),board,Path(package),result)
    assert mapped['reference_count']==176 and mapped['reference_cells']==4
    layer=next(x for x in result.board.layers if x.source and x.name.endswith('.drl') and x.native_drill_dialect=='wavecam_single')
    layer.name='unproven-drill-group.drl'
    with pytest.raises(ValueError,match='original through-hole proof'):
        board_geometry(board,t,result)
