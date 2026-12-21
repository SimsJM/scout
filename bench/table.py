import json
import sys

r = []
for f in sys.argv[1:]:
    try: r += [json.loads(l) for l in open(f)]
    except FileNotFoundError: pass
t = {}
for x in r: t.setdefault(x["site"], {})[x["method"]] = x
for s, m in t.items():
    print(f"{s:20}", " | ".join(f"{k}:{m[k]['verdict'][:5]:5} {m[k]['status']!s:4} {m[k]['chars']:>6}c {m[k]['why'][:26]:26}" for k in "ABCD" if k in m))
