"""Closed-world proof contracts for the v2 design checklist.

Only in-process adapters create proofs. An import may supply observations,
never a verdict. A fresh binding per parent per run also invalidates proofs
after a geometry, catalog, configuration or evidence change.
"""
from dataclasses import dataclass, field
from enum import Enum


class Scope(Enum):
    UNKNOWN = "适用性待证"
    IN = "适用"
    OUT = "已证实不适用"
    CONFLICT = "适用性冲突"


class Verdict(Enum):
    OPEN = "待补证据"
    PASS = "规则判定符合"
    FAIL = "规则判定不符合"
    NA = "条件不适用"


class Block(Enum):
    MISSING = "缺证据"
    TODO = "算法待实现"
    JUDGMENT = "工程判断"
    INVALID = "证据冲突或版本失效"


@dataclass(frozen=True)
class Need:
    key: str
    bundle: str
    detail: str


@dataclass(frozen=True)
class Atom:
    key: str
    needs: tuple[Need, ...]
    block: Block = Block.MISSING
    required: bool = True


@dataclass(frozen=True)
class Binding:
    rule: str
    revision: str
    run: object = field(default_factory=object, repr=False)


@dataclass(frozen=True)
class Proof:
    binding: Binding
    atom: str
    scope: Scope
    truth: bool | None
    source: str
    verified: bool = False
    complete: bool = False


@dataclass(frozen=True)
class Assessment:
    binding: Binding
    verdict: Verdict
    proofs: tuple[Proof, ...]
    blockers: tuple[tuple[str, Block], ...] = ()
    needs: tuple[Need, ...] = ()

    @property
    def action(self):
        return "；".join(dict.fromkeys(b.value for _, b in self.blockers))


CAD = "同版 CAD 属性工作簿"
ARTWORK = "同版制造图层"
ASSEMBLY = "同版装配清单"
PROCESS = "生产路线/设备/治具"
LIMITS = "批准条款限值"
ENGINEER = "工程专项确认"
VERSION = Need("revision", CAD, "核对 Gerber Job 版本与工作簿 Board Revision、同原点及顶视图毫米坐标")
COPPER = Need("copper", ARTWORK, "可完整解析的同面铜层、唯一同心焊盘与对应属性")
DRILL = Need("drill", ARTWORK, "完整钻孔图层、孔径、坐标及明确镀性")
PARTS = Need("components", ASSEMBLY, "components 完整位号、安装类型、面别和引脚数，coverage.components=true")
ENVELOPE = Need("envelopes", ASSEMBLY, "同版器件含引脚包络 xy/size/rotation，coverage.component_envelopes=true")
PROFILE = Need("profile", ARTWORK, "确认闭合生产 Profile，排除虚拟补缝")
INK = Need("legend", ARTWORK, "按面提供完整正片丝印和明确 FileFunction")
HOLES = Need("cad_hole_connections", CAD, "HoleConnection、PhysicalLead 和 WireEnd，完整物理引线/导线端与镀孔逐一匹配")
GRIP = Atom("grip", (PROFILE, PARTS, ENVELOPE,
    Need("grip_edges", PROCESS, "process.grip_edges 全部实际夹持线段，coverage.grip_edges=true"),
    Need("grip_component_min", LIMITS, "批准的 grip_component_min 及来源")))
TRACK = Atom("track", (PROFILE, PARTS, ENVELOPE,
    Need("track_without_rail", PROCESS, "明确 process.track_without_rail 与过炉适用条件"),
    Need("track_component_min", LIMITS, "批准的 track_component_min 及来源")))


def cad_atom(key, sheet, *extra):
    return Atom(key, (VERSION, Need(key, CAD, f"{sheet}（{key}）及 Coverage 完整性声明"), *extra))


# Identity is the catalog version + rule id + child key, never display text.
RULES = {
    "4.16.10a": (cad_atom("cad_locating_holes", "LocatingHole", DRILL),),
    "4.16.10c": (cad_atom("fiducials", "Mark", COPPER),),
    "4.16.10d": (cad_atom("cad_test_points", "TestPoint", COPPER),),
    "4.16.10e": (cad_atom("cad_smd_pads", "SMDPad", COPPER, PARTS),),
    "4.3.3b": (GRIP, TRACK),
    "T21.03": (GRIP,),
    "4.4.1a": (
        Atom("stroke", (INK, Need("silk_width_min", LIMITS, "批准的 silk_width_min 及来源"))),
        Atom("character_height", (Need("silk_text_min", ENGINEER, "逐字字高与 silk_text_min，尚无完整字形判定"),), Block.TODO),
        Atom("appearance", (Need("appearance", ENGINEER, "颜色、对比度与可辨识性须工程确认"),), Block.JUDGMENT),
    ),
    "4.6.2f": (Atom("single_side_dip", (DRILL, COPPER, PARTS,
        Need("dip_scope", PROCESS, "确认单面板及插件适用性，适用时另核对孔和焊盘"))),),
}

# Explicit requests for legacy producers. These are never closure authority.
REQUESTS = {
    "T21.30": (VERSION, HOLES, PARTS, DRILL),
    "T21.31": (VERSION, HOLES, PARTS, DRILL),
    "T21.01": (PARTS, COPPER, Need("smd_pads", CAD, "small_two_terminal 与 smd_pads 的 1/2 脚完整映射")),
    "T21.02": (INK, COPPER, Need("pad_role", ARTWORK, "同面 X2 普通焊盘身份或同包 Pad Master 与真实开窗")),
    "T21.07": (PARTS, COPPER, Need("electrical_pairs", CAD,
        "electrical_terminals 实际端子包络及网络，electrical_pairs 逐对 min_mm、limit_source、limit_confirmed 与完整性")),
    "4.3.2": (PROFILE, COPPER, Need("edge", LIMITS, "edge_trace_pad、edge_copper 及实际禁布区与安装孔例外")),
    "4.4.1b": (INK, COPPER, Need("openings", ARTWORK, "两面完整阻焊开窗、明确极性与同版露铜净距限值")),
    "4.16.10f": (DRILL, COPPER, Need("plating", CAD, "核对 PTH/NPTH 属性、跨层范围与 NPTH 同心铜盘身份")),
    "4.6.2c": (DRILL, COPPER, Need("shielded_slots", PROCESS,
        "确认波峰焊面、holes、process.shielded_slots 完整性与 wave_slot_pad_gap")),
}


def assess(binding, proofs, *, available=()):
    """Existential counterexample, universal pass and positive exclusion.

    A missing sibling cannot erase a verified counterexample. A stale,
    conflicting or foreign proof invalidates the input set before reduction.
    """
    proofs = tuple(proofs)
    atoms = RULES.get(binding.rule)
    if not atoms:
        return Assessment(binding, Verdict.OPEN, proofs, ((binding.rule, Block.TODO),))
    expected = {a.key: a for a in atoms}
    indexed = {}
    for p in proofs:
        if (p.binding != binding or p.atom not in expected or p.atom in indexed
                or p.scope is Scope.CONFLICT or not isinstance(p.scope, Scope)
                or (p.truth is not None and (type(p.truth) is not bool or p.scope is not Scope.IN))):
            return Assessment(binding, Verdict.OPEN, proofs, ((p.atom, Block.INVALID),),
                              tuple(dict.fromkeys(n for a in atoms for n in a.needs)))
        indexed[p.atom] = p
    blockers, needs = [], []
    passed = excluded = 0
    for a in atoms:
        if not a.required:
            continue
        p = indexed.get(a.key)
        if p and p.verified is True and isinstance(p.source, str) and p.source.strip():
            if p.scope is Scope.OUT and p.complete is True:
                excluded += 1
                continue
            if p.scope is Scope.IN and a.block is Block.MISSING:
                if p.truth is False:
                    return Assessment(binding, Verdict.FAIL, proofs)
                if p.truth is True and p.complete is True:
                    passed += 1
                    continue
        blockers.append((a.key, a.block))
        needs.extend(n for n in a.needs if n.key not in available)
    verdict = Verdict.OPEN
    if not blockers:
        if passed:
            verdict = Verdict.PASS
        elif excluded:
            verdict = Verdict.NA
    return Assessment(binding, verdict, proofs, tuple(blockers), tuple(dict.fromkeys(needs)))
