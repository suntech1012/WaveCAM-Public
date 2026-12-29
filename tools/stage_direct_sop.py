"""Build the optional isolated SOP runtime from the two authorized, pinned ZIPs.

Run from a source checkout before building a wheel. No network, dynamic imports
from user-selected caches, or changes to the SOP checkout. The matcher, catalog
and exchange writer are reused. Only public WaveCAM reader seams are adapted.
"""
import ast
import hashlib
import io
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import zipfile

KIT = "779202ccaeab13c4568201f40dd7607820a3012141c8ac46c579fbb003399b81"
EXCHANGE = "d1a72ec4c12baa5e825aacde68f6a8ef7a99d883c55c452c7a89b926564832df"
INDEX = "modeling/official-model-index-10.0.4-arch-signed-d73a14ac2e0f.json"
MODULES = ("generic_import sop_public_import_adapter sop_gerber_anchor_bridge "
           "sop_model_registry sop_model_library_service sop_gerber_anchors "
           "sop_structural_model_match sop_universal_model_bridge sop_universal_model_match").split()


def pinned(path, pin):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("Unexpected SOP ZIP version or digest")
    return zipfile.ZipFile(io.BytesIO(raw))


def replace(s, a, b):
    if s.count(a) != 1:
        raise ValueError("Unexpected SOP adapter source: " + a)
    return s.replace(a, b)


def adapt(name, s):
    # Isolate the staged copy. Never change sys.path or patch the running SOP.
    s = re.sub(r"(?m)^(\s*)from (sop_\w+|generic_import) import ",r"\1from .\2 import ",s)
    s = s.replace("from wavecam_preview import ", "from ..direct_sources import ")
    if name=="generic_import":
        s = replace(s, "from .sop_public_import_adapter import enabled,inventory\n    if enabled():return inventory(paths,source_files,opts)",
                    "from ..direct_sources import inventory\n    return inventory(paths,source_files,opts)")
        # Only the public adapter is installed here. Omit the private reader path.
        s = replace(s,"    from clearcam import dfm_source_association as native_assoc",
                    "    from types import SimpleNamespace")
        s = s[:s.index("    assoc=isolate(native_assoc")] + "    return SimpleNamespace(**bom)\n\n" + s[s.index("def _from_snapshot"):]
        s = s[:s.index("    connect_wavecam()", s.index("def _from_snapshot"))] + "\n\n" + s[s.index("def import_manufacturing"):]
    if name=="sop_public_import_adapter":
        s = replace(s, "    from clearcam import dfm_bom as b", "    from .generic_import import _sop_native_parsers\n    b = _sop_native_parsers()")
        s = replace(s, "    from clearcam.dfm_bom import _header,REF", "    from .generic_import import _sop_native_parsers\n    b = _sop_native_parsers()\n    _header,REF = b._header,b.REF")
        s = replace(s, 'state="public_parser_unverified",issue="公开基线缺少可核验X2位号与焊盘关联"',
                    'state="raw_cpl",issue=""')
        s = replace(s,"公开WaveCAM基线缺少原版X2焊盘归属；CPL名义位置不得自动定位","需独立核验 X2 和坐标")
        s = replace(s,"公开WaveCAM v1.5.0兼容清点；缺少原版X2焊盘归属/轮廓认证接口，禁止自动定位及生产","三源清点不代表自动定位及生产批准")
        s = replace(s, '"footprint":("Footprint","PCB Footprint")',
                    '"footprint":("Footprint","PCB Footprint","Package"),"value":("Val","Value"),'
                    '"lcsc_sku":("LCSC","LCSC Part #"),"mpn":("MPN","Manufacturer Part Number")')
        s = replace(s,'if v("footprint") is not None else None,state=',
                    'if v("footprint") is not None else None,'
                    '**{k:str(v(k)).strip() if v(k) is not None else None for k in ("value","lcsc_sku","mpn")},state=')
        s = replace(s,'len(found["footprint"])<=1','all(len(cols)<=1 for cols in found.values())')
        s = replace(s,'"sku":("LCSC Part #","JLCPCB Part #","Supplier SKU")',
                    '"sku":("LCSC Part #","JLCPCB Part #","Supplier SKU","LCSC")')
        # Keep BOM comment evidence (e.g., DNP) even if Value is present.
        s = replace(s, '("material","mpn","sku","description","value","footprint","process"',
                    '("comment","material","mpn","sku","description","value","footprint","process"')
        # Preserve product revision and exclusion evidence for SOP _identity.
        # Do not interpret component-specific "Part Revision" as a board revision.
        s = replace(s, '"process":("Process","Operation","工序")',
                    '"revision":("PCB Revision","Board Revision","Revision","版本"),'
                    '"process":("Process","Operation","工序")')
        s = replace(s, 'keys=("material",', 'keys=("revision","material",')
        s = replace(s, 'out[ref]=dict(state=state,', 'out[ref]=dict(state=state,revision=val("revision"),')
        s = replace(s, '"side":("Layer","Side")',
                    '"revision":("PCB Revision","Board Revision","Revision","版本"),"side":("Layer","Side")')
        s = replace(s, '    def check(lines):\n        for n,row in lines[:30]:\n            found=',
                    '    alias.update(dnp=b.ALIASES["dnp"],status=b.ALIASES["status"])\n'
                    '    def check(lines):\n        for n,row in lines[:30]:\n            found=')
        s = replace(s, '        out.append(dict(ref=ref,source_row=n,',
                    '        flag,fit=_header(v("dnp")),_header(v("status"))\n'
                    '        require((not flag or flag in b.YES|b.NO|b.DNP) and (not fit or fit in b.YES|b.NO|b.DNP|b.FITTED),"未知 CPL 装配状态")\n'
                    '        off=flag in b.YES|b.DNP or fit in b.NO|b.DNP\n'
                    '        require(not (off and (flag in b.NO or fit in b.YES|b.FITTED)),"CPL 装配状态冲突")\n'
                    '        out.append(dict(ref=ref,dnp=off,revision=v("revision"),source_row=n,')
    if name=="sop_gerber_anchor_bridge":
        s = replace(s,"    from clearcam.dfm_drill_report import plating",
                    '    def plating(layer, flash):\n        return r["geometry"]["drill_tools"][layer.name].get(str(flash.aperture.code))')
    return s


def functions(source, names):
    # Reuse the exact geometry functions without importing FreeCAD, a web
    # renderer or any hard-coded board-specific sample/approval entry point.
    parts = [ast.get_source_segment(source, n) for n in ast.parse(source).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    if len(parts) != len(names):
        raise ValueError("Missing SOP geometry functions")
    return "\n\n".join(parts)


def build(kit, exchange, dest):
    if dest.exists():
        raise FileExistsError("Stage in a clean checkout: " + str(dest))
    with pinned(kit,KIT) as z, pinned(exchange,EXCHANGE) as ex, TemporaryDirectory(dir=dest.parent) as temp:
        p = Path(temp)/"_sop"
        (p/"modeling").mkdir(parents=True)
        (p/INDEX).write_bytes(z.read(INDEX))
        def read(name):
            return z.read(name+".py").decode("utf-8-sig").replace("\r\n","\n")
        def write(name, text):
            compile(text, name, "exec")
            (p/(name+".py")).write_text(text,encoding="utf8",newline="\n")
        write("__init__", '"""Private local SOP runtime, staged only from pinned source kits."""\n')
        for name in MODULES:
            write(name,adapt(name,read(name)))
        writer=ex.read("delivery/source/sop_wavecam_exchange.py").decode("utf-8-sig")
        write("sop_wavecam_exchange",writer[:writer.index("def export_current_reference")])
        geom = ("import re, math\nfrom math import radians, sin, cos\n"
                "from .sop_gerber_anchors import require, number, point\n\n")
        geom += functions(read("sop_physical_model_binding"),
                          {"_only","_step_units","rigid_pose","_transform"})+"\n\n"
        geom += functions(read("sop_three_source_smt_background"),{"_pose","_flash_poly"})+"\n"
        write("binding",geom)
        # Keep the SOP terminal, rigid-pose and dual sweep tests. Only
        # substitute the missing FreeCAD-specific topology operations.
        physical = read("sop_physical_model_binding")
        dip = functions(physical, {
            "_check_slot", "_round_drills", "_x2_flashes", "_holes", "_pose_from_evidence",
            "_seat_partition", "_terminal_faces", "_map_terminals", "_sweep", "inspect_geometry", "_passed"})
        dip = re.sub(r"(?m)^    from check_sw6 import .*\n", "", dip)
        for old, new in (
            ('shape.ShapeType == "Solid"', 'shape.raw.ShapeType() == occ.TopAbs_SOLID'),
            ('all(isinstance(f.Surface, Part.Plane) for f in mounted.Faces)\n'
             '                and all(isinstance(e.Curve, Part.Line) for e in mounted.Edges)', 'occ.polyhedral(mounted)'),
            ('Part.makeCylinder(r, hi-lo, V(*xy, lo))', 'occ.cylinder(r, hi-lo, (*xy, lo))'),
            ('engine="FreeCAD/Part/OCC", freecad=".".join(App.Version()[:3]), occ=Part.OCC_VERSION',
             'engine="OCCT via OCP", ocp=occ.version')):
            dip = replace(dip,old,new)
        dip = dip.replace("auto.bounds(", "anchors.bounds(").replace("Part.makeCompound(", "occ.compound(")
        header = ("import re, math\nfrom . import sop_gerber_anchors as anchors, sop_universal_model_match as auto\n"
                  "from .sop_gerber_anchors import JOIN, number, point, require\n"
                  "from .sop_model_registry import digest, MIN_RADIAL_SHRINK as SHRINK\n"
                  "from .binding import _only, _transform, rigid_pose\nfrom .. import direct_occ as occ\n"
                  "from ..direct_occ import below_seat, bounds, horizontal, placed, solid_volume\n")
        limits = physical[physical.index("EPS = 1e-6"):physical.index("SHRINK = MIN_RADIAL_SHRINK")]
        write("dip", header + limits + dip + "\n")
        p.rename(dest)


if __name__=="__main__":
    if len(sys.argv)!=3:
        raise SystemExit("usage: stage_direct_sop.py SOP-source-kit.zip exchange-increment.zip")
    build(*sys.argv[1:],Path(__file__).resolve().parents[1]/"src"/"clearcam"/"_sop")
