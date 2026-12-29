"""Explicit, review-only production profile association. Never repair source artwork."""
from copy import copy
from pathlib import Path
from .model import Board
from .dfm_nominal import nominal_contours

def validated_profile(board,layer):
    if board.preview_only_reason:raise ValueError("工程仅供预览，不能确认生产板框")
    candidate=copy(layer)
    candidate.kind="板框"
    # Require a genuinely exact closed region. A simulated contour, an open
    # annotation layer or a flash plot cannot become verified manufacturing data.
    contour=nominal_contours(Board(layers=[candidate]))
    if contour is None or contour[2][0]:
        raise ValueError("该图层不是唯一可信的无缝闭合生产板框；请选择独立 Profile")
    try:
        from shapely import Polygon
        shape=Polygon()
        for ring in contour[0]:shape=shape.symmetric_difference(Polygon(ring))
        if not shape.is_valid or shape.is_empty or shape.area<=0:
            raise ValueError("板框拓扑无效")
    except ImportError:raise ValueError("缺少板框几何验证组件")
    # Reject obvious coordinate/scale mistakes relative to existing copper.
    # Do not require all copper inside: outside copper is a legitimate DFM risk.
    copper=[l.bounds for l in board.layers if l.kind in ("顶层线路","底层线路","内层线路") and l.bounds]
    if copper:
        l,b,r,t=shape.bounds
        if not any(not(q.right<l or q.left>r or q.top<b or q.bottom>t) for q in copper):
            raise ValueError("生产板框和当前铜层范围不相交，请核对单位和原点")
    return candidate

def import_profile(board,path):
    p=Path(path)
    if not p.is_file() or not 0<p.stat().st_size<=16*1024*1024:
        raise ValueError("请选择有效的独立 Gerber Profile 文件")
    from .gerber import parse_gerber
    return validated_profile(board,parse_gerber(p))
