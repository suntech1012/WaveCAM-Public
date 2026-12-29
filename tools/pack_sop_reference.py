"""Package a locally generated SOP static scene and its exact original sources.
Example: python tools/pack_sop_reference.py scene.json product.wcsop --gerber Gerber.zip --bom BOM.csv --cpl CPL.csv
The scene JSON is the renderer's structured payload, with a wrapper containing
schema=pcba-sop/reference-scene-package/1, sources, and scene. No HTML executes.
"""
import argparse,hashlib,json,zipfile
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('scene',type=Path);p.add_argument('output',type=Path)
for k in ('gerber','bom','cpl'):p.add_argument('--'+k,type=Path,required=True)
for k in ('cad','license'):p.add_argument('--'+k,type=Path)
a=p.parse_args()
if a.scene.stat().st_size>32*1024*1024:raise SystemExit("scene too large")
data=json.loads(a.scene.read_text(encoding='utf-8-sig'))
if data.get('schema')!='pcba-sop/reference-scene-package/1' or data['scene'].get('production_approved') is not False:
    raise SystemExit("Not a supported reference scene")
files={k:getattr(a,k) for k in ('gerber','bom','cpl','cad','license') if getattr(a,k)}
if files.keys()!=data['sources'].keys():raise SystemExit("Source set differs from scene")
for k,f in files.items():
    info=data['sources'][k]
    if f.stat().st_size>128*1024*1024 or info['bytes']!=f.stat().st_size or info['sha256']!=hashlib.sha256(f.read_bytes()).hexdigest():
        raise SystemExit("Source hash mismatch: "+k)
if a.output.exists():raise SystemExit("Output exists; choose a new filename")
with zipfile.ZipFile(a.output,'x',zipfile.ZIP_DEFLATED) as z:
    z.write(a.scene,'scene.json')
    for k,f in files.items():z.write(f,'inputs/'+k)
print("Saved",a.output)
