
import math
from types import SimpleNamespace
from clearcam.dfm_nominal import nominal_contours,nominal_edge_rows,nominal_drill
from clearcam.dfm_batch_ai import review_route,ai_candidates,grouped_evidence
from clearcam.model import Board,Layer,Draw,Aperture,Point,Flash


def draw(a,b):
    return Draw(Point(*a),Point(*b),Aperture(10,"C",.01))


def outline(gap):
    vertices=[(0,0),(10,0),(10,4),(4,4),(4,10),(0,10),(0,gap)]
    return Layer("outline","板框",draws=[draw(a,b) for a,b in zip(vertices,vertices[1:])])


def test_closed_concave_outline_and_microgap_only_nominal():
    copper=Layer("outer","顶层线路",flashes=[Flash(Point(3.3,7),Aperture(15,"C",1.))])
    for gap,count in [(0,0),(.02,1)]:
        profile=nominal_contours(Board(layers=[outline(gap)]))
        assert profile and profile[-1][0]==count
        value,*_=nominal_edge_rows(profile,[],[copper],"copper")
        assert math.isclose(value,.2,abs_tol=.001)
    assert nominal_contours(Board(layers=[outline(.1)])) is None
    assert nominal_contours(Board(layers=[outline(0),outline(.02)])) is None


def test_nominal_drill_does_not_use_untrusted_format_warnings():
    l=Layer("d","钻孔",warnings=["已忽略 1 个无图元文件：Status Report.Txt"])
    assert nominal_drill([l]).drill_depth=="through" and l.drill_depth!="through"
    l.warnings.append("坐标格式未确定")
    assert nominal_drill([l]) is None


def test_default_does_not_send_deterministic_or_missing_items_to_ai():
    items=[({"check":"silk","title":"丝印净距","evidence":"开窗"},SimpleNamespace(status="风险候选",xy=(1,2))),
           ({"check":"","title":"确认板材","evidence":"叠层"},SimpleNamespace(status="待补证据",xy=None)),
           ({"check":"dip_smt","title":"混装间距","evidence":"生产图"},SimpleNamespace(status="风险候选",xy=(1,2)))]
    assert [review_route(*p) for p in items]==["local","evidence","ai"]
    assert ai_candidates(items)==items[2:]
    assert grouped_evidence(*items[1])=="叠层与板材"

def test_nominal_copper_edge_includes_straight_trace_and_rotated_obround():
    profile=nominal_contours(Board(layers=[outline(0)]))
    circular=Flash(Point(2,2),Aperture(10,"C",.5))
    trace=Draw(Point(.35,1),Point(.35,3),Aperture(11,"C",.4))
    layer=Layer("outer","顶层线路",flashes=[circular],draws=[trace])
    value,_,_,count,_=nominal_edge_rows(profile,[],[layer],"copper")
    assert count==2 and math.isclose(value,.15,abs_tol=1e-9)
    # The long axis points toward the right boundary of the concave outline.
    long_pad=Flash(Point(3.25,7),Aperture(12,"O",.4,1.2,rotation=90))
    layer=Layer("outer","顶层线路",flashes=[circular,long_pad])
    value,_,_,count,_=nominal_edge_rows(profile,[],[layer],"copper")
    assert count==2 and math.isclose(value,.15,abs_tol=1e-9)


def test_nominal_copper_edge_does_not_measure_erased_dark_copper():
    profile=nominal_contours(Board(layers=[outline(0)]))
    ap=Aperture(10,"C",.5)
    layer=Layer("outer","顶层线路",flashes=[
        Flash(Point(.3,2),ap),Flash(Point(.3,2),ap,polarity="C")])
    assert nominal_edge_rows(profile,[],[layer],"copper") is None


def test_missing_shapely_preserves_only_complete_positive_geometry(monkeypatch):
    import sys
    from clearcam import dfm
    monkeypatch.setitem(sys.modules, "clearcam.copper", None)
    layer = Layer("top", "顶层线路", draws=[draw((1, 1), (2, 1))])
    board = Board(layers=[outline(0), layer])

    def rows():
        return [r for r in dfm.analyze(board, dfm.load_rules()) if r[1] == "铜到板框"]

    result = rows()[-1]
    assert result[0] == "未配置" and math.isclose(result[2], .995)
    assert "Shapely" in result[8]
    layer.flashes.append(Flash(Point(1, 1), Aperture(11, "C", 1), "C"))
    assert rows()[-1][0] == "待复核" and all(r[2] is None for r in rows())


def test_inconsistent_order_never_passes_configured_circle_shortcut():
    from clearcam import dfm
    profile = Layer("outline", "板框", file_function=("profile",), draws=[
        draw((0,0),(10,0)), draw((10,0),(10,10)), draw((10,10),(0,10)), draw((0,10),(0,0))])
    layer = Layer("top", "顶层线路", flashes=[Flash(Point(3,3), Aperture(10,"C",1))],
                  native_paint_order=bytes([0]))
    data = dict(source="synthetic", version="test", rules={
        "copper_edge": dict(enabled=True, min_mm=.1, clause="synthetic")})
    row, = dfm.analyze(Board(layers=[profile,layer]), data)
    assert row[0] == "待复核" and row[2] is None
