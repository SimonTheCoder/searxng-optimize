#!/usr/bin/env python3
"""SearXNG engine stability scanner.

Tests every engine entry in a settings.yml against a running SearXNG instance
using the JSON search API, with result-ATTRIBUTION verification:

  - pure   : all results come from the requested engine (filter matched, engine works)
  - mixed  : results come from many engines -> the engines= filter did not match
             (engine banned, errored, or not loaded); SearXNG silently fell back
             to a full search. NOT a pass.
  - empty  : zero results, zero exceptions (engine ran but found nothing, or banned)
  - error  : HTTP-level failure / timeout

An engine counts as STABLE only if it is `pure` with results>0 and exceptions==0
in ALL rounds. Low default parallelism avoids tripping per-engine bans.

Usage:
  python3 scan_engines.py --settings /path/to/settings.yml \
      --base-url http://127.0.0.1:3003 \
      --rounds 2 --parallel 3 --out scan_results.json

Exit code 0 on success; results JSON contains {"stable": [...], "all": {...}}.
"""
import argparse
import collections
import concurrent.futures
import json
import re
import sys
import time
import urllib.parse
import urllib.request


def parse_engine_entries(settings_path):
    """Parse the engines: block of a SearXNG settings.yml (no YAML dep needed)."""
    txt = open(settings_path, encoding="utf-8").read()
    if "\nengines:\n" not in txt:
        sys.exit("error: no 'engines:' block found in settings file")
    block = txt.split("\nengines:\n", 1)[1]
    entries, cur = [], None
    for line in block.splitlines():
        if line.startswith("  - "):
            if cur:
                entries.append(cur)
            cur = {"name": line[4:].strip().removeprefix("name:").strip()}
        elif cur is not None:
            m = re.match(r"\s{4}([a-z_]+):\s*(.*)", line)
            if m and not line.lstrip().startswith("#"):
                k, v = m.group(1), m.group(2).split("#")[0].strip()
                if k == "categories":
                    v = re.findall(r"\w+", v)
                cur[k] = v
    if cur:
        entries.append(cur)
    return [e for e in entries if "name" in e and "engine" in e]


def probe(base_url, entry, timeout):
    """Run one attributed query for a single engine entry."""
    params = urllib.parse.urlencode(
        {"q": "test", "format": "json", "engines": entry["name"], "language": "en"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(f"{base_url}/search?{params}", timeout=timeout) as r:
            data = json.loads(r.read())
    except Exception as ex:
        return {"name": entry["name"], "engine": entry["engine"], "state": "error",
                "detail": str(ex)[:80], "secs": round(time.time() - t0, 1)}
    dt = round(time.time() - t0, 1)
    res = data.get("results", [])
    excs = data.get("exceptions", {})
    nexc = sum(len(v) for v in excs.values()) if isinstance(excs, dict) else 0
    attr = collections.Counter(r.get("engine") for r in res)
    if not res:
        state = "empty" if nexc == 0 else "fail"
    elif len(attr) == 1:
        state = "pure"
    else:
        state = "mixed"
    return {"name": entry["name"], "engine": entry["engine"], "state": state,
            "results": len(res), "exceptions": nexc, "secs": dt,
            "top": attr.most_common(2)}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--settings", required=True, help="path to settings.yml")
    ap.add_argument("--base-url", default="http://127.0.0.1:3003",
                    help="running SearXNG instance (default: %(default)s)")
    ap.add_argument("--rounds", type=int, default=2,
                    help="confirmation rounds; engine must pass all (default: %(default)s)")
    ap.add_argument("--parallel", type=int, default=3,
                    help="concurrent probes; keep <=4 to avoid engine bans (default: %(default)s)")
    ap.add_argument("--timeout", type=float, default=40.0, help="per-request timeout")
    ap.add_argument("--cooldown", type=float, default=30.0,
                    help="seconds to sleep between rounds (default: %(default)s)")
    ap.add_argument("--out", default="engine_scan.json", help="results JSON path")
    args = ap.parse_args()

    entries = parse_engine_entries(args.settings)
    print(f"parsed {len(entries)} engine entries", file=sys.stderr)

    verdict = {}
    for rnd in range(1, args.rounds + 1):
        print(f"--- round {rnd}/{args.rounds} ---", file=sys.stderr)
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.parallel) as pool:
            out = list(pool.map(lambda e: probe(args.base_url, e, args.timeout), entries))
        for r in out:
            verdict.setdefault(r["name"], []).append(r)
        states = collections.Counter(r["state"] for r in out)
        print(f"round {rnd} states: {dict(states)}", file=sys.stderr)
        if rnd < args.rounds:
            time.sleep(args.cooldown)

    stable = []
    for name, rs in verdict.items():
        if all(r["state"] == "pure" and r.get("results", 0) > 0
               and r.get("exceptions", 0) == 0 for r in rs):
            stable.append({"name": name, "engine": rs[0]["engine"],
                           "secs": [r["secs"] for r in rs]})
    stable.sort(key=lambda x: sum(x["secs"]) / len(x["secs"]))

    json.dump({"stable": stable, "all": verdict}, open(args.out, "w"), indent=1)
    print(f"\nSTABLE (pure in all {args.rounds} rounds): {len(stable)}/{len(verdict)}",
          file=sys.stderr)
    print(f"results written to {args.out}", file=sys.stderr)
    for s in stable:
        avg = sum(s["secs"]) / len(s["secs"])
        print(f"{s['name']:35} {s['engine']:25} avg={avg:.1f}s")


if __name__ == "__main__":
    main()
