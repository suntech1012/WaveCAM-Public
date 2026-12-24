"""RS-274X/X2 and XNC file-level fabrication roles."""
from __future__ import annotations

import re

_ROLE = re.compile(r"(?:%|(?m:^[ \t]*;#@![ \t]*))TF\.FileFunction,([^*%\r\n]+)", re.I)
_SIDE = {"top": "顶层", "bot": "底层", "bottom": "底层"}
_FILMS = {"soldermask": "阻焊", "legend": "丝印", "paste": "钢网"}


def apply_file_function(layer, text):
    polarities = {v.strip().lower() for v in re.findall(
        r"(?:%|\*)\s*TF\.FilePolarity,([^*%]*)", text, re.I)}
    if polarities:
        layer.file_polarity = polarities.pop() if len(polarities) == 1 else "unknown"
    match = _ROLE.search(text)
    if not match:
        return
    role = tuple(part.strip().casefold() for part in match[1].split(","))
    layer.file_function = role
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
