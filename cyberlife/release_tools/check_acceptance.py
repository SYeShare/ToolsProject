"""Check current manual acceptance structure and inheritance, not human test results."""
import argparse
from pathlib import Path
import re

ENTRY=re.compile(r"^- \[([ xX])\] \*\*([A-Z0-9-]+)\*\* ([^\n]+)(.*?)(?=^- \[[ xX]\] \*\*|^## |^### |\Z)",re.M|re.S)

def read(path):
    text=path.read_text(encoding="utf-8")
    rows={}
    for match in ENTRY.finditer(text):
        state,key,step,notes=match.groups()
        if key in rows:raise ValueError(f"{path.name}: duplicate {key}")
        if not step.strip() or not re.search(r"^\s+- 预期[:：]\s*\S",notes,re.M):
            raise ValueError(f"{path.name}: missing step/expected {key}")
        rows[key]=(state.lower(),step,notes)
    # Detect malformed task rows instead of silently dropping them.
    candidates=re.findall(r"^- \[[ xX]\]",text,re.M)
    if not rows or len(candidates)!=len(rows):raise ValueError(f"{path.name}: malformed or empty checklist")
    return rows

def check(current,previous,version,schema):
    rows=read(current)
    old=read(previous)
    text=current.read_text(encoding="utf-8")
    if version not in text or "schema"+str(schema) not in text:
        raise ValueError("Current version/schema not stated")
    missing=[key for key in old if key not in rows]
    if missing:raise ValueError("Missing inherited cases: "+", ".join(missing))
    for key in old:
        if "来源：" not in rows[key][2] or "本阶段影响：" not in rows[key][2]:
            raise ValueError("Missing source/impact for "+key)
    print(f"{current.name}: {len(rows)} cases, {len(rows)-len(old)} new, {len(old)} inherited, {sum(v[0]=='x' for v in rows.values())} human checked")
    print("Structure and inheritance verified; steps still require manual review against actual implementation.")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("current",type=Path)
    p.add_argument("previous",type=Path)
    p.add_argument("--version",required=True)
    p.add_argument("--schema",required=True,type=int)
    a=p.parse_args()
    check(a.current,a.previous,a.version,a.schema)
