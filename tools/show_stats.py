"""Print repair records + stream stats from decision logs."""
import json
import sys
from pathlib import Path

for path in sys.argv[1:]:
    d = json.loads(Path(path).read_text())
    print(f"== {Path(path).name}  elapsed={d['elapsed_s']}s "
          f"validator={d['validator']}")
    for f in d["files"]:
        for r in f["repairs"]:
            ss = r.get("stream_stats") or {}
            ss = {k: v for k, v in ss.items() if k != "latency_sample"}
            print(f"  round {r['round']} {r['generator'] or '-':14s} "
                  f"cand={r['candidates_tested']:<8d} ok={r['success']} "
                  f"t={r['elapsed_s']:.2f}s")
            if ss:
                print(f"    {ss}")
