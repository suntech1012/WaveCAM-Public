"""Conservative bounds only. No macro rendering, rewriting or writer override."""
from math import hypot, isfinite

# Canonical non-comment records of the KiCad corner-centres + radius aperture.
# A name alone says nothing about the dark extents.
_ROUND = (
    "4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0",
    "1,1,$1+$1,$2,$3", "1,1,$1+$1,$4,$5",
    "1,1,$1+$1,$6,$7", "1,1,$1+$1,$8,$9",
    "20,1,$1+$1,$2,$3,$4,$5,0", "20,1,$1+$1,$4,$5,$6,$7,0",
    "20,1,$1+$1,$6,$7,$8,$9,0", "20,1,$1+$1,$8,$9,$2,$3,0",
)


def macro_radius(definition, parameters, scale):
    """Optional import adapter. Stage83 can supply its own certified bounds in mm."""
    if scale != 1 or not all(map(isfinite, parameters)):
        return None
    records = tuple(r.strip() for r in definition.split("*")[1:]
                    if r.strip() and not r.strip().startswith(("0 ", "0,")))
    if records == _ROUND and len(parameters) == 10 and parameters[0] > 0:
        return parameters[0] + max(hypot(*parameters[i:i+2]) for i in (1, 3, 5, 7))
    # One closed outline, rotated about the aperture origin. No expressions.
    if len(records) == len(parameters) == 1:
        fields = records[0].split(",")
        if fields[:2] == ["4", "1"] and fields[-1] == "$1":
            try:
                count = int(fields[2])
                coords = tuple(map(float, fields[3:-1]))
            except (ValueError, IndexError):
                return None
            if (3 <= count <= 256 and len(coords) == 2*(count+1)
                    and all(map(isfinite, coords)) and coords[:2] == coords[-2:]):
                return max(hypot(x, y) for x, y in zip(coords[::2], coords[1::2]))
    return None
