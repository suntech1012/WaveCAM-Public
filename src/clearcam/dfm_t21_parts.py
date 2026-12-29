"""Offline T21.01 nominal package evidence. Never used as physical body limits."""
from pathlib import Path
import re

# Exact LCSC SKU -> MPN associations supplied with the verified public library.
# Only nominal package classes are used. No body tolerances, population or
# package size inferred from a supplier, reference, name or footprint string.
_LCSC = "https://www.lcsc.com/product-detail/{}.html"
_UNIROYAL = "https://xonstorage.z8.web.core.windows.net/pdf/uniroyal_0402wgj0107tce_apr22_xonlink.pdf#page=4"
_VERIFIED = (
    ("C52923", "CL05A105KA5NQNC", "0402", "small_two_terminal",
     "https://product.samsungsem.com/mlcc/CL05A105KA5NQN.do"),
    ("C1525", "CL05B104KO5NNNC", "0402", "small_two_terminal",
     "https://product.samsungsem.com/mlcc/CL05B104KO5NNN.do"),
    ("C1555", "0402CG220J500NT", "0402", "small_two_terminal",
     "https://www.fhcomp.com/en/product_info/?prod_code=0402CG220J500NT"),
    ("C25905", "0402WGF5101TCE", "0402", "small_two_terminal", _UNIROYAL),
    ("C25104", "0402WGF3300TCE", "0402", "small_two_terminal", _UNIROYAL),
    ("C4109", "0402WGF2001TCE", "0402", "small_two_terminal", _UNIROYAL),
    ("C434447", "SZYY0402B", "0402", "small_two_terminal", _LCSC.format("C434447")),
    ("C2837790", "RB161QS-40T18R", "SMD1006", "small_two_terminal",
     "https://www.rohm.com/products/diodes/schottky-barrier-diodes/ultra-low-vf/rb161qs-40-product"),
    ("C914087", "BSMD0402L-050", "0402", "small_two_terminal",
     "https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2024/11/C960018.pdf#page=4"),
    ("C520860", "TS-1092S-B3D2-G", "6.1×3.6 mm", "larger", _LCSC.format("C520860")),
)


def verified_parts(path=None):
    """Import explicitly verified additions only. The caller confirms their
    provenance separately from board identity. Source URLs are never opened.
    """
    rows = list(_VERIFIED)
    internal = []
    if path is not None:
        from .dfm_source_association import _csv
        data = _csv(Path(path))
        if len(data)<2:
            raise ValueError("T21.01 物料库缺少明细")
        if data[0] == ["LCSC", "MPN", "nominal_package", "scope", "source"]:
            rows.extend(data[1:])
        elif data[0] == ["Material Code", "MPN", "nominal_package", "scope", "source"]:
            internal.extend(data[1:])
        else:
            raise ValueError("T21.01 物料库表头无效")
    parts, identities = {}, {}
    for row in rows:
        if len(row) != 5 or not all(v.strip() == v and 0 < len(v) <= 512 and v.isprintable() for v in row):
            raise ValueError("T21.01 物料记录缺失或无效")
        sku, mpn, package, scope, source = row
        if (not re.fullmatch(r"C[0-9]{1,12}", sku) or sku in parts
                or scope not in ("small_two_terminal", "larger")
                or not re.fullmatch(r"https://[^/\s]+/\S+", source)
                or mpn in {"-", "?"} or package in {"-", "?"}):
            raise ValueError("T21.01 物料 SKU、范围或来源缺失或冲突")
        # A second SKU cannot reclassify an existing MPN. Reject conflicting
        # explicit classifications for the same nominal package as well.
        for key in (("mpn", mpn.casefold()), ("package", package.casefold())):
            if identities.setdefault(key, scope) != scope:
                raise ValueError("T21.01 同一料号或规格存在矛盾分类")
        parts[sku] = dict(mpn=mpn, nominal_package=package, scope=scope,
                          sku_source=_LCSC.format(sku), package_source=source)
    for row in internal:
        if len(row)!=5 or not all(v.strip()==v and 0<len(v)<=512 and v.isprintable() for v in row):
            raise ValueError("企业物料库记录不完整")
        code,mpn,package,scope,source=row
        key="material:"+code
        if (len(code)>80 or key in parts or code in {"-","?"} or mpn in {"-","?"} or package in {"-","?"}
                or scope not in ("small_two_terminal","larger") or source in {"-","?"}):
            raise ValueError("企业料号或规格分类冲突")
        for identity in (("mpn",mpn.casefold()),("package",package.casefold())):
            if identities.setdefault(identity,scope)!=scope:
                raise ValueError("企业料号与已核验规格矛盾")
        parts[key]=dict(mpn=mpn,nominal_package=package,scope=scope,material_code=code,package_source=source)
    return parts
