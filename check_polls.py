"""Standalone verification script for all JSON poll banks inside data/."""
import json
import os
import re
from collections import Counter

import config
import poll_generator


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def main() -> int:
    files = [f for f in poll_generator.list_data_files() if f.lower().endswith(".json")]
    print(f"Found {len(files)} JSON file(s) in {config.DATA_DIR}:\n")

    seen = {}
    all_polls = []
    errors = []

    for fn in files:
        fpath = os.path.join(config.DATA_DIR, fn)
        data = json.load(open(fpath, encoding="utf-8"))
        items = data if isinstance(data, list) else data.get("polls", [])
        ku, ar = poll_generator.count_languages(items)
        print(f"  {fn:30s} | total={len(items):3d} | KU={ku:3d} | AR={ar:2d}")
        for i, p in enumerate(items):
            q = str(p.get("question", "")).strip()
            opts = [str(o).strip() for o in p.get("options", [])]
            cid = p.get("correct_option_id")
            expl = str(p.get("explanation", "")).strip()
            src = str(p.get("source", "")).strip()
            if not q or utf16_len(q) > 300:
                errors.append(f"{fn}#{i}: bad question len={utf16_len(q)}")
            if len(opts) < 2 or len(opts) > 10 or len({o.lower() for o in opts}) != len(opts):
                errors.append(f"{fn}#{i}: invalid/duplicate options")
            for o in opts:
                if not o or utf16_len(o) > 100:
                    errors.append(f"{fn}#{i}: bad option len={utf16_len(o)}")
            if not isinstance(cid, int) or not (0 <= cid < len(opts)):
                errors.append(f"{fn}#{i}: invalid correct_option_id={cid}")
            comb = f"{expl} ({src})" if (src and src not in expl and expl) else (expl or src)
            if utf16_len(comb) > 200:
                errors.append(f"{fn}#{i}: explanation+source len={utf16_len(comb)} > 200")
            nq = re.sub(r"\s+", " ", q.lower()).strip()
            if nq in seen:
                errors.append(f"{fn}#{i}: duplicate of {seen[nq]}")
            seen[nq] = f"{fn}#{i}"
            all_polls.append(p)

    ku, ar = poll_generator.count_languages(all_polls)
    cids = dict(sorted(Counter(p["correct_option_id"] for p in all_polls).items()))
    print(f"\nTotal: {len(all_polls)} | KU={ku} ({ku*100/len(all_polls):.1f}%) | AR={ar} ({ar*100/len(all_polls):.1f}%)")
    print(f"Answer index distribution: {cids}")
    print(f"Distinct subjects/sources: {len(poll_generator.get_source_breakdown(all_polls))}")
    if errors:
        print(f"\nERRORS ({len(errors)}):")
        for e in errors[:25]:
            print("  -", e)
        return 1
    print("\nALL CHECKS PASSED WITH ZERO ERRORS!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
