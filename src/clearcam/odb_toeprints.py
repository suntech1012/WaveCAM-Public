"""Bounded ODB++Design TOP/EDA linkage in the selected step; design evidence only."""
from collections import Counter, defaultdict
from math import isfinite
import re

_NAME = re.compile(r"[!-~]{1,256}\Z")
_INDEX = re.compile(r"[0-9]{1,8}\Z")
_LIMIT = 300_000


def _name(s):
    return s if _NAME.fullmatch(s) else ""


def _index(s):
    if not _INDEX.fullmatch(s):
        raise ValueError("invalid index")
    return int(s)


def _records(blob):
    for line in (blob or b"").decode("latin-1").splitlines():
        tokens = line.split(";", 1)[0].split()
        if tokens:
            yield tokens


def _eda(blob):
    packages = []
    nets = []
    links = defaultdict(list)
    errors = Counter()
    pkg = None
    invalid_packages = set()
    net = None
    subnet = -1
    count = 0
    for t in _records(blob):
        op = t[0]
        if op == "PKG":
            pkg = []
            packages.append(pkg)
            net = None
            if len(t) < 7 or not _name(t[1]):
                invalid_packages.add(len(packages)-1)
                errors["invalid_package"] += 1
        elif op == "PIN":
            if pkg is None:
                errors["orphan_package_pin"] += 1
                continue
            # Append a placeholder even if malformed, preserving physical index.
            name = _name(t[1]) if len(t) >= 8 else ""
            pkg.append(name)
            if not name:
                errors["invalid_package_pin"] += 1
        elif op == "NET":
            name = _name(t[1]) if len(t) == 2 else ""
            nets.append(name)
            net = len(nets)-1
            subnet = -1
            pkg = None
            if not name:
                errors["invalid_net"] += 1
        elif op == "SNT":
            if net is None:
                errors["orphan_subnet"] += 1
                continue
            subnet += 1  # ALL subnet types, not merely TOP.
            if len(t) >= 2 and t[1] == "TOP":
                try:
                    if len(t) != 5 or t[2] not in {"T", "B"}:
                        raise ValueError("invalid TOP link")
                    key = (t[2], _index(t[3]), _index(t[4]))
                    links[key].append((net, subnet))
                except ValueError:
                    errors["invalid_subnet_top"] += 1
            elif len(t) < 2 or t[1] not in {"VIA", "TRC", "PLN"}:
                errors["unsupported_subnet"] += 1
        if op in {"PKG", "PIN", "NET", "SNT"}:
            count += 1
            if count > _LIMIT:
                raise ValueError("EDA indexed record limit")
    return packages, nets, links, errors, invalid_packages


def _toeprints(blob, side, source, errors, *, default_units=None):
    units = []
    for t in _records(blob):
        if t[0].startswith("UNITS"):
            units.append(t)
            if len(units)>1:
                break
    if not units and default_units in {"MM","INCH"}:
        scale=25.4 if default_units=="INCH" else 1.
    elif units in ([["UNITS=MM"]], [["UNITS=INCH"]]):
        scale=25.4 if units[0][0].endswith("INCH") else 1.
    else:
        errors["invalid_component_units"] += 1
        scale=None
    out = []
    comp = -1
    ordinal = -1
    ref = ""
    package = None
    for t in _records(blob):
        if t[0] == "CMP":
            comp += 1
            ordinal = -1
            ref = ""
            package = None
            try:
                if len(t) != 8 or not _name(t[6]):
                    raise ValueError("invalid CMP")
                package = _index(t[1])
                ref = t[6]
            except ValueError:
                errors["invalid_component"] += 1
        elif t[0] == "TOP":
            ordinal += 1
            row = dict(side=side, component_ordinal=comp, toeprint_ordinal=ordinal,
                       ref=ref, package_index=package, source=source)
            try:
                if comp < 0 or not ref or package is None or scale is None or len(t) != 9:
                    raise ValueError("invalid TOP structure")
                pidx, net, subnet = map(_index, (t[1], t[6], t[7]))
                x, y, angle = float(t[2])*scale, float(t[3])*scale, float(t[4])
                if (not all(map(isfinite, (x,y,angle))) or max(abs(x),abs(y)) > 1_000_000
                        or t[5] not in {"N","M"} or not _name(t[8])):
                    raise ValueError("invalid TOP fields")
                row.update(pin_index=pidx, pin_name=t[8], x_mm=x, y_mm=y,
                           rotation=(-angle)%360, mirrored=t[5]=="M",
                           net_index=net, subnet_index=subnet)
            except (ValueError, OverflowError):
                row["issue"] = "invalid_toeprint"
            out.append(row)
            if len(out)>_LIMIT:
                raise ValueError("toeprint count limit")
    return out


def associate_odb_toeprints(board, files, base, layers, notes, *, default_units=None):
    eda = files.get(base+"eda/data")
    rows = []
    errors = Counter()
    seen_sides = set()
    for _, (name, fields) in layers:
        if (name not in {"comp_+_top","comp_+_bot"} or
                (fields.get("TYPE"), fields.get("CONTEXT"), fields.get("POLARITY")) !=
                ("COMPONENT","BOARD","POSITIVE")):
            continue
        side = "T" if name.endswith("_top") else "B"
        if side in seen_sides:
            errors["duplicate_component_layer"] += 1
            continue
        seen_sides.add(side)
        source = base+"layers/"+name+"/components"
        blob = files.get(source)
        if blob is None:
            errors["missing_component_layer"] += 1
            continue
        rows.extend(_toeprints(blob,side,source,errors,default_units=default_units))
    if not seen_sides and not eda:
        return
    if not rows and not errors and not eda:
        return
    if eda is None:
        errors["missing_eda"] += 1
    packages,nets,links,eda_errors,invalid_packages = _eda(eda)
    errors.update(eda_errors)
    if not rows and not links and not errors:
        return
    key_counts = Counter((r["side"], r["component_ordinal"], r.get("pin_index"))
                         for r in rows if "pin_index" in r)
    comp_refs = Counter(c.refdes.casefold() for c in board.components)
    adopted = {(c.refdes, "T" if c.side=="top" else "B")
               for c in board.components if comp_refs[c.refdes.casefold()]==1
               and c.side in {"top","bottom"}}
    used_keys = set()
    matched = []
    unresolved = []
    for row in rows:
        key = (row["side"], row["component_ordinal"], row["toeprint_ordinal"])
        used_keys.add(key)
        why = row.get("issue")
        if not why:
            pidx, pkg, net = row["pin_index"], row["package_index"], row["net_index"]
            if (row["ref"],row["side"]) not in adopted:
                why = "unadopted_component"
            elif key_counts[(row["side"],row["component_ordinal"],pidx)]!=1:
                why = "duplicate_pin_index"
            elif pkg in invalid_packages or pkg>=len(packages) or pidx>=len(packages[pkg]) or packages[pkg][pidx]!=row["pin_name"]:
                why = "package_pin_mismatch"
            elif net>=len(nets) or not nets[net]:
                why = "missing_net"
            elif links.get(key,[]) != [(net,row["subnet_index"])]:
                why = "missing_duplicate_or_conflicting_snt_link"
        if why:
            unresolved.append(dict(row,issue=why))
        else:
            matched.append(dict(row,net_name=nets[row["net_index"]]))
    extras = sorted(set(links)-used_keys)
    errors.update(r["issue"] for r in unresolved)
    if extras:
        errors["extra_snt_links"] += len(extras)
    board.reported_odb_pins = dict(source=base+"eda/data", source_records=len(rows),
        package_count=len(packages),net_count=len(nets),snt_top_records=sum(map(len,links.values())),
        matched=matched,unresolved=unresolved,extra_links=extras,issues=dict(errors),
        scope="design_metadata_only")
    if errors:
        notes.add("ODB++ 引脚设计数据存在关联缺口；未推断实际连通或焊接质量")
    else:
        notes.add("ODB++ 引脚索引关联仅为设计资料，不代表实际连通或焊接质量")


def evidence_rows(report):
    if not report:
        return []
    def row(status,description):
        return (status,"ODB++ 引脚/网络设计核对",None,None,"",None,None,"",
                description,"本地设计资料","","装配资料")
    result=[row("资料补充",
        f"源引脚 {report['source_records']} 个；精确索引、封装引脚名称与 EDA 网络/子网一致 "
        f"{len(report['matched'])} 个；{report['net_count']} 个源网络。"
        "仅设计资料关联；不代表实际导通、铜面接触、焊接质量或制造验收。")]
    if report["issues"]:
        result.append(row("待补证据",
            f"未关联 {len(report['unresolved'])} 个；孤立 SNT {len(report['extra_links'])} 个；"
            +"、".join(f"{k}: {v}" for k,v in sorted(report["issues"].items()))))
    return result
