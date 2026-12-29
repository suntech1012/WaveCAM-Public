"""Adapters from live, same-review measurements to v2 checklist proofs."""
from dataclasses import replace
from math import isfinite

from shapely.errors import GEOSException

from .dfm_atomic import (Assessment, Binding, Block, Need, Proof, RULES, REQUESTS,
                         Scope, Verdict, VERSION, ENGINEER, ASSEMBLY, assess)
from .dfm_company import Result, PENDING, CANDIDATE

MEASURED = "已实测·待补证据"
CAD_IDS = {"4.16.10a", "4.16.10c", "4.16.10d", "4.16.10e"}
ASSEMBLY_REV = Need("board_revision", ASSEMBLY, "补充资料 board_revision 须与当前 Gerber Job 版本一致")


def _revision(value):
    if not isinstance(value, str) or value.strip().casefold() in ("unknown", "none", "未知") or "?" in value:
        return ""
    return value.strip()


class AtomicReview:
    def __init__(self, board, snapshot, facts, evidence, profile, native_smd_inventory=None):
        self.board, self.snap, self.facts, self.ev = board, snapshot, facts, evidence
        job = board.reported_job or {}
        self.rev = _revision(job.get("revision"))
        self.conflict = job.get("size_state") == "不一致"
        self.limits = (profile or {}).get("values", {})
        self.source = (profile or {}).get("source", "")
        self.cache = {}
        self.native_npth_inventory=(native_smd_inventory or {}).get("npth_inventory")
        from .dfm_scope_inventory import scope_flags
        self.inventory = scope_flags(evidence)

    def handles(self, item):
        return item["id"] in RULES and item["check"] == ""

    def requests(self, item, result):
        """Routing only. Do not create new decisions for other algorithms."""
        from .dfm_ai_evidence import QUALITATIVE
        if result.status in (Verdict.PASS.value, Verdict.FAIL.value, Verdict.NA.value, "本条件不适用"):
            return result
        rule = item["id"]
        if rule in QUALITATIVE:
            needs = (Need("engineering", ENGINEER, "核对本条适用性、批准条款及同版实际事实，需工程判断"),)
            block = Block.JUDGMENT
        elif rule in REQUESTS:
            needs, block = REQUESTS[rule], Block.MISSING
            if result.status == "算法待实现/专项确认":
                block = Block.TODO
        else:
            return result
        return replace(result, atomic=Assessment(Binding(rule, self.rev), Verdict.OPEN, (),
                                                ((rule, block),), needs))

    def _version(self, cad):
        keys = ("cad_workbook_revision", "board_revision") if cad else ("board_revision",)
        versions = [_revision(self.ev[k]) for k in keys if k in self.ev]
        if (self.conflict or self.ev.get("stale") is True or self.ev.get("conflict") is True
                or len(set(versions)) > 1 or (self.rev and versions and versions[0] != self.rev)):
            return Scope.CONFLICT
        return Scope.IN if self.rev and versions else Scope.UNKNOWN

    def _configured(self, *keys):
        return (isinstance(self.source, str) and bool(self.source.strip())
                and all(type(self.limits.get(k)) in (int, float) and isfinite(self.limits[k])
                        and self.limits[k] > 0 for k in keys))

    def _scope(self, key):
        """Keep declarations separate. The legacy positive-wins merge loses conflicts."""
        from .dfm_full import process_facts
        local = [v for k, v in self.facts.process if k == key]
        local.append(process_facts(self.facts).get(key))
        external = [self.ev.get("process", {}).get(key), self.inventory.get(key)]
        values = {v for v in local + external if type(v) is bool}
        if len(values) > 1:
            return Scope.CONFLICT
        if not values:
            return Scope.UNKNOWN
        if not any(type(v) is bool for v in local):
            state = self._version(False)
            if state is not Scope.IN:
                return state
        return Scope.IN if True in values else Scope.OUT

    def _cad(self, rule):
        from .dfm_cad_checks import locating_holes, mark_attributes, smd_attributes, testpoint_attributes
        if rule == "4.16.10a":
            return locating_holes(self.board, self.ev)
        check = {"4.16.10c": mark_attributes, "4.16.10d": testpoint_attributes,
                 "4.16.10e": smd_attributes}[rule]
        return check(self.snap, self.ev)

    def _grip(self, atom):
        from .dfm_grip import grip_clearance
        key = atom.key + "_component_min"
        if self._configured(key) and atom.key not in self.cache:
            self.cache[atom.key] = grip_clearance(self.snap, self.board, self.ev,
                                                  self.limits[key], track=atom.key == "track")
        return self.cache.get(atom.key)

    def evaluate(self, item, prior):
        rule = item["id"]
        binding = Binding(rule, self.rev)
        proofs, readings, available = [], [], set()
        atoms = RULES[rule]
        cad = rule in CAD_IDS
        version = Scope.IN

        def record(atom, reading, origin, *, allow_fail=False, allow_na=False):
            if not reading:
                return
            readings.append(reading)
            if reading.status == Verdict.PASS.value and not allow_fail:
                proofs.append(Proof(binding, atom.key, Scope.IN, True, origin, True, True))
            elif reading.status == Verdict.FAIL.value and allow_fail:
                proofs.append(Proof(binding, atom.key, Scope.IN, False, origin, True))
            elif reading.status == Verdict.NA.value and allow_na:
                proofs.append(Proof(binding, atom.key, Scope.OUT, None, origin, True, True))

        from .dfm_full import SCOPES
        scope_key = SCOPES.get(item["scope"])
        scope = self._scope(scope_key) if scope_key else Scope.UNKNOWN
        try:
            if scope is Scope.CONFLICT:
                version = Scope.CONFLICT
            elif rule == "4.6.2f":
                if item["scope"] == "单面板插件":
                    from .dfm_applicability import multilayer_proof
                    if scope is Scope.OUT:
                        record(atoms[0], prior, "confirmed_no_dip", allow_na=True)
                    elif self.snap is not None:
                        record(atoms[0], multilayer_proof(self.snap), "multilayer_proof", allow_na=True)
            elif prior.status in (Verdict.NA.value, "本条件不适用") or scope is Scope.OUT:
                # A positive local measurement cannot override an excluded scope.
                version = Scope.CONFLICT
            elif (rule=="4.16.10e" and item["title"]=="核对 SMD 焊盘属性" and item["scope"]=="有 SMD"
                  and self.board.reported_odb_smd is not None and "cad_smd_pads" not in self.ev):
                if self._version(True) is Scope.CONFLICT or self.inventory.get("smt") is False:
                    version=Scope.CONFLICT
                else:
                    from .odb_smd_attributes import result as odb_smd_result
                    record(atoms[0],odb_smd_result(self.board),"embedded_odb_native_smd_property")
            elif self.snap is None or scope_key and scope is Scope.UNKNOWN:
                pass
            elif rule == "4.4.1a":
                from .dfm_clause_checks import silk_width_result
                if self._configured("silk_width_min", "silk_width_pref") and item["scope"] == "有丝印":
                    available.add("silk_width_min")
                    reading = silk_width_result(self.snap, self.limits, self.source, True)
                    record(atoms[0], reading, "confirmed_thin_silk", allow_fail=True)
            elif (rule == "4.16.10a" and item["scope"]=="有封装定位孔"
                  and item["title"].startswith("核对 NPTH 定位孔是否在钻孔层")
                  and self.native_npth_inventory and "cad_locating_holes" not in self.ev):
                if self._version(True) is Scope.CONFLICT:
                    version=Scope.CONFLICT
                else:
                    from .dfm_native_npth import native_npth_result
                    record(atoms[0],native_npth_result(self.board,self.native_npth_inventory),
                           "confirmed_native_CAD_and_source_drill",allow_na=True)
            elif rule == "4.16.10e" and prior.status == Verdict.PASS.value:
                if ("cad_smd_pads" in self.ev or self._version(True) is Scope.CONFLICT
                        or self.inventory.get("smt") is False):
                    version = Scope.CONFLICT
                else:
                    record(atoms[0], prior, "native_smd_result")
            else:
                version = self._version(cad)
                if version is Scope.IN:
                    if cad:
                        available.add(VERSION.key)
                        record(atoms[0], self._cad(rule), "CAD/" + self.rev,
                               allow_na=rule in ("4.16.10a", "4.16.10c"))
                    else:
                        for atom in atoms:
                            if self._configured(atom.key + "_component_min"):
                                available.add(atom.key + "_component_min")
                            record(atom, self._grip(atom), "grip_clearance/" + self.source)
        except (ValueError, ArithmeticError, TypeError, KeyError, AttributeError, GEOSException):
            version = Scope.CONFLICT
        if version is Scope.CONFLICT:
            proofs.append(Proof(binding, atoms[0].key, Scope.CONFLICT, None, "revision/scope"))
        result = assess(binding, proofs, available=available)
        if rule in ("4.3.3b", "T21.03") and self._version(False) is not Scope.IN:
            result = replace(result, needs=(ASSEMBLY_REV, *result.needs))
        if readings:
            primary = next((x for x in readings if x.status == CANDIDATE), readings[0])
            def combined(field):
                return "；".join(getattr(x, field) for x in readings if getattr(x, field)) or None
            prior = Result(primary.status, combined("note"), primary.xy, combined("measured"), combined("limit"))
        if result.verdict is not Verdict.OPEN:
            return replace(prior, status=result.verdict.value, atomic=result)
        if version is Scope.CONFLICT:
            prior = Result(PENDING, "适用性或资料版本冲突，证据无效，需重新核对。")
        elif prior.status in (Verdict.PASS.value, Verdict.FAIL.value, Verdict.NA.value, "本条件不适用") and not readings:
            prior = Result(PENDING, "缺少可核实的适用性或同版证据。")
        status = CANDIDATE if prior.status == CANDIDATE else MEASURED if prior.measured else PENDING
        detail = "、".join(f"{k}（{b.value}）" for k, b in result.blockers)
        return replace(prior, status=status, note=prior.note + " 待核对 " + detail, atomic=result)
