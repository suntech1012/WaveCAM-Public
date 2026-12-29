"""RS-274X/X2 and XNC file-level fabrication roles."""
from __future__ import annotations

import re

# Ucamco Gerber Layer Format 2024.05 §4.1, §5.1: a standardized
# G04 #@! attribute carries the identical semantics as its native TF command.
_NATIVE=re.compile(r"TF\.(FileFunction|FilePolarity),([^*%\r\n]+)",re.I)
_COMMENT=re.compile(r"(?m)(?:^|(?<=\*))\s*G04[ \t]*#@![ \t]*TF\.(FileFunction|FilePolarity),([^*%\r\n]+)\*",re.I)
_XNC=re.compile(r"(?m)^[ \t]*;[ \t]*#@![ \t]*TF\.(FileFunction|FilePolarity),([^*%\r\n]+)(?:\*|\r?$)",re.I)
_SIDE = {"top": "顶层", "bot": "底层", "bottom": "底层"}
_FILMS = {"soldermask": "阻焊", "legend": "丝印", "paste": "钢网"}


def apply_file_function(layer, text):
    values={"filefunction":set(),"filepolarity":set()}
    def add(name,value):
        values[name.casefold()].add(tuple(part.strip().casefold() for part in value.split(",")))
    # In percent blocks, only full TF commands, never embedded text or
    # aperture macro primitive strings, may supply file attributes.
    for section in text.split("%")[1::2]:
        if section.lstrip().upper().startswith("AM"):continue
        for cmd in section.split("*"):
            match=_NATIVE.fullmatch(cmd.strip())
            if match:add(*match.groups())
    for pattern in (_COMMENT,_XNC):
        for name,value in pattern.findall(text):add(name,value)
    polarities=values["filepolarity"]
    if polarities:
        if len(polarities)==1 and next(iter(polarities)) in (("positive",),("negative",)):
            layer.file_polarity=next(iter(polarities))[0]
        else:
            layer.file_polarity="unknown"
            layer.warnings.append("Gerber 文件极性属性冲突或未知")
    roles=values["filefunction"]
    if not roles:return
    if len(roles)!=1:
        layer.warnings.append("Gerber 文件功能属性冲突")
        return
    role=next(iter(roles))
    layer.file_function=role
    name = role[0]
    if name == "copper" and len(role) >= 3:
        if re.fullmatch(r"l[1-9][0-9]{0,3}", role[1]):
            layer.copper_level = int(role[1][1:])
        if role[2] in _SIDE:
            layer.kind = _SIDE[role[2]] + "线路"
        elif role[2] == "inr":
            layer.kind = "内层线路"
    elif name in _FILMS and len(role) >= 2 and role[1] in _SIDE:
        layer.kind = _SIDE[role[1]] + _FILMS[name]
    elif name == "profile":
        layer.kind = "板框"
    elif name in {"plated", "nonplated"}:
        layer.kind = "钻孔"
        layer.drill_plated = name == "plated"
        if len(role) >= 4:
            if all(re.fullmatch(r"[1-9][0-9]{0,3}", p) for p in role[1:3]):
                layer.drill_span = tuple(sorted(map(int, role[1:3])))
            layer.drill_depth = {"pth": "through", "npth": "through",
                                 "blind": "blind", "buried": "buried"}.get(role[3], "unknown")
        else:
            layer.drill_depth = "unknown"
    elif name in {"component", "drillmap"}:
        layer.kind = "其他"
