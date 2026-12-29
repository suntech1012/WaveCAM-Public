"""Public synthetic fixtures only. All integration cases use company.review."""
from dataclasses import replace

from clearcam.dfm_atomic import Binding, Block, Proof, Scope, Verdict, assess
from clearcam.dfm_company import Facts, review, CANDIDATE, PENDING
from clearcam.dfm_review_style import criterion_groups, rule_stats
from clearcam.dfm_scope_profile import MARKER
from clearcam.dfm_worklist import collect_unified_requests, dependency_matrix
from clearcam.model import Board
from test_dfm_applicability import make
from test_dfm_cad_electrical import fixture as cad
from test_dfm_company import catalog
from test_dfm_grip import fixture as grip
from test_dfm_thin_silk import board as silk
from test_dfm_unified_requests import local


def run(board, *ids, evidence=None, values=None, scope="fixture", facts=Facts(), source=MARKER):
    c = catalog()
    c.update(source=source, rules=[dict(id=k, title="同名", scope=scope, check="", page=1,
                                       evidence="检验、采购、板框") for k in ids])
    profile = dict(schema=1, source="synthetic", values=values) if values else None
    return review(board, c, facts, evidence=evidence, clause_profile=profile)


def test_required_coverage_and_positive_exclusion():
    b = Binding("4.3.3b", "A")
    p = Proof(b, "grip", Scope.IN, True, "fixture", True, True)
    q = replace(p, atom="track")
    out = replace(p, truth=None, scope=Scope.OUT)
    assert assess(b, [p, q]).verdict is Verdict.PASS
    assert assess(b, [out, q]).verdict is Verdict.PASS
    assert assess(b, [out, replace(out, atom="track")]).verdict is Verdict.NA
    assert assess(b, [replace(p, truth=False, complete=False)]).verdict is Verdict.FAIL
    for proofs in ([], [out], [p], [p, replace(q, complete=False)], [p, replace(q, source="")],
                   [p, replace(q, verified=False, truth=False)], [p, replace(q, scope=Scope.UNKNOWN)],
                   [p, replace(q, scope=Scope.OUT, truth=False)], [p, replace(q, atom="unknown")],
                   [p, q, replace(q, truth=False)], [out, replace(out, atom="track", complete=False)]):
        assert assess(b, proofs).verdict is Verdict.OPEN


def test_stale_or_conflicting_proof_invalidates_even_a_counterexample():
    b = Binding("4.3.3b", "A")
    bad = Proof(b, "grip", Scope.IN, False, "fixture", True)
    for other in (replace(b, revision="B"), Binding(b.rule, "A"), replace(b, rule="T21.03")):
        assert assess(b, [replace(bad, binding=other)]).verdict is Verdict.OPEN
    assert assess(b, [bad, replace(bad, atom="track", scope=Scope.CONFLICT, truth=None)]).verdict is Verdict.OPEN


def test_live_silk_partial_counterexample_never_promotes_other_atoms():
    values = dict(silk_width_min=.1, silk_width_pref=.15)
    def check(board, scope="有丝印"):
        return run(board, "4.4.1a", scope=scope, values=values)[0][1]
    fail = check(silk())
    assert fail.status == Verdict.FAIL.value and fail.xy and "0.080" in fail.measured
    assert [p.atom for p in fail.atomic.proofs] == ["stroke"]
    assert check(silk(), "其他范围").status == PENDING
    assert check(silk(.2)).atomic.verdict is Verdict.OPEN
    assert {v for _, v in check(silk(.2)).atomic.blockers} == {Block.MISSING, Block.TODO, Block.JUDGMENT}
    untrusted = silk()
    untrusted.layers[0].file_function = ()
    assert check(untrusted).status == CANDIDATE
    assert run(silk(), "4.4.1a", scope="有丝印")[0][1].status == PENDING


def test_cad_measurements_without_unrelated_numeric_profile_and_no_replay():
    b, e = cad()
    b.reported_job = {"revision": "A"}
    ids = ("4.16.10a", "4.16.10d", "4.16.10e")
    def results():
        return [r for _, r in run(b, *ids, evidence=e)]
    assert all(r.status == PENDING for r in results())
    e["cad_workbook_revision"] = "A"
    passed = results()
    assert all(r.status == Verdict.PASS.value and r.measured for r in passed)
    assert "2 个引脚" in passed[2].measured
    e["cad_test_points"][0]["cad_name"] = "P1"
    assert results()[1].status == CANDIDATE
    e["coverage"]["cad_smd_pads"] = False
    assert results()[2].atomic.verdict is Verdict.OPEN
    b.reported_job["revision"] = "B"
    assert all(r.status == PENDING and Block.INVALID in dict(r.atomic.blockers).values() for r in results())
    e["cad_locating_holes"] = []
    assert results()[0].status == PENDING
    b.reported_job["revision"] = "A"
    assert results()[0].status == Verdict.NA.value
    e["stale"] = True
    assert results()[0].status == PENDING
    assert run(b, "4.16.10a", source="custom", evidence=e)[0][1].atomic is None


def test_grip_and_track_share_one_measurement_and_preserve_parents(monkeypatch):
    from clearcam import dfm_grip
    calls = []
    original = dfm_grip.grip_clearance
    def counted(*args, **kwargs):
        calls.append(kwargs["track"])
        return original(*args, **kwargs)
    monkeypatch.setattr(dfm_grip, "grip_clearance", counted)
    b, e = grip()
    b.reported_job = {"revision": "A"}
    e["board_revision"] = "A"
    def results():
        return [r for _, r in run(b, "T21.03", "4.3.3b", evidence=e,
                                   values=dict(grip_component_min=5, track_component_min=5))]
    assert all(r.status == Verdict.PASS.value for r in results())
    assert sorted(calls) == [False, True]
    del e["process"]["track_without_rail"]
    a, c = results()
    assert a.status == Verdict.PASS.value and c.atomic.verdict is Verdict.OPEN
    assert [k for k, _ in c.atomic.blockers] == ["track"]
    e["components"][0]["xy"] = [10, 3]
    assert all(r.status == CANDIDATE for r in results())


def test_exact_requests_group_once_without_changing_accounting():
    report = run(Board(), "4.16.10a", "4.16.10d", "4.16.10e", "4.2.1", "4.4.1a")
    entries = [local(i, item["title"], r.status, item["evidence"]) for i, (item, r) in enumerate(report)]
    groups = criterion_groups(entries)
    rows = collect_unified_requests(entries, report, groups=groups)
    matrix = {n.key: ids for n, ids in dependency_matrix(groups, report).items()}
    assert rule_stats(entries) == (5, 5) and len(rows) == 5
    assert matrix["revision"] == ["4.16.10a", "4.16.10d", "4.16.10e"]
    assert matrix["copper"] == ["4.16.10d", "4.16.10e"]
    assert "检验" not in rows[0][2] and "cad_locating_holes" in rows[0][4]
    assert rows[3][-1] == "工程判断" and "算法待实现" in rows[4][-1]
    entries[0] = local(0, "同名", "规则判定符合", "")
    assert rule_stats(entries) == (5, 4)
    assert len(collect_unified_requests(entries, report)) == 4


def test_single_side_requires_positive_evidence():
    item = dict(scope="单面板插件")
    assert run(Board(), "4.6.2f", **item)[0][1].status == PENDING
    b = make()
    assert run(b, "4.6.2f", **item)[0][1].status == Verdict.NA.value
    assert run(b, "4.6.2f", **item, facts=Facts(process=(("dip", False),)),
               evidence={"process": {"dip": True}})[0][1].status == PENDING
    empty = Board(reported_job={"revision": "A"})
    e = {"components": [{"ref": "R1", "mount": "SMT"}], "coverage": {"components": True}}
    for rev in (None, "B", "A"):
        e["board_revision"] = rev
        expected = Verdict.NA.value if rev == "A" else PENDING
        assert run(empty, "4.6.2f", **item, evidence=e)[0][1].status == expected
    e["stale"] = True
    assert run(empty, "4.6.2f", **item, evidence=e)[0][1].status == PENDING


def test_cad_proof_cannot_override_scope_or_explicit_conflict():
    b, e = cad()
    b.reported_job = {"revision": "A"}
    e["cad_workbook_revision"] = "A"
    r = run(b, "4.16.10d", evidence=e, scope="有测试方案")[0][1]
    assert r.status == PENDING
    r = run(b, "4.16.10d", evidence=e, scope="有测试方案", facts=Facts(process=(("test", False),)))[0][1]
    assert r.status == PENDING
    from test_dfm_native_smd import board, inv
    c = catalog()
    c.update(source=MARKER, rules=[dict(id="4.16.10e", title="核对 SMD 焊盘属性", scope="有 SMD",
                                        check="", page=1, evidence="fixture")])
    assert review(board(), c, Facts(), native_smd_inventory=inv())[0][1].status == Verdict.PASS.value
    e = {"cad_smd_pads": [], "coverage": {"cad_smd_pads": True}}
    assert review(board(), c, Facts(), evidence=e, native_smd_inventory=inv())[0][1].status == PENDING
