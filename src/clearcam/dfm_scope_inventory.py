"""Positive and negative scope proof use independent complete evidence inventories."""
from collections import Counter

def scope_flags(e):
    cover=e.get("coverage",{})
    affirmative=set();negative=set();unknown=set()
    def trait(r,k):
        mount=r.get("mount")
        if k=="smt":return mount=="SMT" if mount in ("SMT","DIP") else None
        if k=="dip":return mount=="DIP" if mount in ("SMT","DIP") else None
        if k=="bga":
            if str(r.get("family","")).casefold()=="bga" or r.get("bga") is True:return True
            if r.get("bga") is False:return False
            if mount=="DIP":return False
            return None
        if k=="small_smt":
            if r.get("small_two_terminal") is True:return True
            if r.get("small_two_terminal") is False or mount=="DIP":return False
            return None
        if k=="moisture":return r.get(k) if type(r.get(k)) is bool else None
    # Two sources may disagree; a positive declaration always defeats negative.
    # An incomplete scope inventory cannot be used to override a complete one.
    all_refs=set()
    for source in ("assembly_scope","components"):
        records=e.get(source,[])
        if isinstance(records,list):
            all_refs.update(str(r.get("ref") or "").strip().upper() for r in records if isinstance(r,dict) and r.get("ref"))
    for source in ("assembly_scope","components"):
        records=e.get(source,[])
        if not isinstance(records,list) or not records:continue
        if any(not isinstance(r,dict) for r in records):continue
        refs=Counter(str(r.get("ref") or "").strip().upper() for r in records)
        complete=cover.get(source) is True and set(refs)==all_refs and all(k and n==1 for k,n in refs.items())
        if source=="assembly_scope":
            complete=complete and all(isinstance(r.get("material"),str) and r["material"].strip() for r in records)
        for k in ("smt","dip","bga","small_smt","moisture"):
            vals=[trait(r,k) for r in records]
            if any(v is True for v in vals):affirmative.add(k)
            if complete:
                if all(v is False for v in vals):negative.add(k)
                elif any(v is None for v in vals):unknown.add(k)
    return {**{k:False for k in negative-affirmative-unknown},**{k:True for k in affirmative}}
