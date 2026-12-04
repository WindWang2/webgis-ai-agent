"""开发期校验脚本（不入库）：重建 registry → 全量谓词扫描 → 按文件输出剩余违规。

用法：python scripts_dev/strict_scan_progress.py [family-substring ...]
"""
import collections
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")

from app.tools import init_tools
from app.tools.registry import ToolRegistry
from app.services.chat.pi_native_surface import pi_surface_for_spawn
from app.services.chat.pi_strict_hygiene import strict_reject_nodes, strict_class

registry = ToolRegistry()
init_tools(registry)
surface = pi_surface_for_spawn(registry)
tools = surface["tools"]

src = {}
for p in sorted(Path("app").rglob("*.py")):
    if "test" in str(p) or str(p).startswith("app/extensions"):
        continue
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        continue
    for m in re.finditer(r'name\s*=\s*"([a-z0-9_]+)"', text):
        src.setdefault(m.group(1), str(p))
    for m in re.finditer(r'"name"\s*:\s*"([a-z0-9_]+)"', text):
        src.setdefault(m.group(1), str(p))

fams = collections.defaultdict(lambda: {"violating": 0, "classes": collections.Counter(), "tools": []})
clean = 0
for t in tools:
    name = t.get("name", "?")
    rej = strict_reject_nodes(t.get("parameters"))
    if rej["bare"] or rej["keyword"] or rej["other"]:
        fam = src.get(name, "?UNMAPPED?")
        fams[fam]["violating"] += 1
        fams[fam]["tools"].append(name)
        for b in ("bare", "keyword", "other"):
            for n in rej[b]:
                fams[fam]["classes"][strict_class(n) if b == "other" else b] += 1
    else:
        clean += 1

total = len(tools)
print(f"clean={clean}/{total} strict_ratio={clean/total:.4f}")
filters = [a for a in sys.argv[1:]]
for fam, d in sorted(fams.items(), key=lambda kv: -kv[1]["violating"]):
    if filters and not any(f in fam for f in filters):
        continue
    print(f"{d['violating']:4d}  {fam}  {dict(d['classes'])}  {sorted(d['tools'])[:6]}")
