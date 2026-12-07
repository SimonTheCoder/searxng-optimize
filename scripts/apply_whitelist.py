#!/usr/bin/env python3
"""Apply an engine-stability whitelist to a SearXNG settings.yml.

Adds `disabled: true` to every engine entry whose `name` is NOT in the
whitelist (from scan_engines.py results or a manually provided list), and
optionally tunes outgoing connection settings. The original file is backed up
next to the target unless --no-backup.

Usage:
  python3 apply_whitelist.py --settings /path/to/settings.yml \
      --scan engine_scan.json \
      [--allow-extra "google,bing"] \
      [--request-timeout 6.0] [--pool-maxsize 50] \
      [--out settings_new.yml]

Prints a summary of enabled/disabled counts. Validate the output with
`python3 -c "import yaml; yaml.safe_load(open(...))"` before deploying.
"""
import argparse
import json
import re
import shutil
import sys
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--settings", required=True, help="input settings.yml")
    ap.add_argument("--scan", help="scan_engines.py results JSON (uses its 'stable' list)")
    ap.add_argument("--allow-extra", default="",
                    help="comma-separated engine names to enable in addition to scan results")
    ap.add_argument("--request-timeout", type=float,
                    help="set outgoing.request_timeout (recommended ~6.0)")
    ap.add_argument("--pool-maxsize", type=int,
                    help="set outgoing.pool_maxsize (recommended ~50)")
    ap.add_argument("--out", help="output path (default: in-place with .bak timestamp)")
    ap.add_argument("--no-backup", action="store_true")
    args = ap.parse_args()

    whitelist = set()
    if args.scan:
        scan = json.load(open(args.scan))
        whitelist |= {s["name"] for s in scan.get("stable", [])}
    whitelist |= {n.strip() for n in args.allow_extra.split(",") if n.strip()}
    if not whitelist:
        sys.exit("error: empty whitelist (pass --scan and/or --allow-extra)")

    lines = open(args.settings, encoding="utf-8").read().splitlines(keepends=True)
    out, in_engines, n_enabled, n_disabled, strip_next = [], False, 0, 0, False
    for line in lines:
        if line.startswith("engines:"):
            in_engines = True
            out.append(line)
            continue
        if in_engines and line.startswith("  - "):
            m = re.match(r"  - name:\s*(.+?)\s*$", line)
            name = m.group(1) if m else None
            out.append(line)
            if name in whitelist:
                n_enabled += 1
                strip_next = True  # drop any existing disabled flag on whitelisted entries
            else:
                out.append("    disabled: true\n")
                n_disabled += 1
            continue
        if strip_next and re.match(r"\s*disabled:\s*true", line):
            strip_next = False
            continue
        strip_next = False
        if in_engines and line.strip() and not line.startswith(" ") and not line.startswith("#"):
            in_engines = False
        out.append(line)

    text = "".join(out)
    if args.request_timeout is not None:
        text, n = re.subn(r"(?m)^(\s*)request_timeout:\s*[\d.]+",
                          rf"\g<1>request_timeout: {args.request_timeout}", text, count=1)
        if not n:
            print("warn: request_timeout not found; add it under 'outgoing:' manually",
                  file=sys.stderr)
    if args.pool_maxsize is not None:
        text, n = re.subn(r"(?m)^(\s*)pool_maxsize:\s*\d+",
                          rf"\g<1>pool_maxsize: {args.pool_maxsize}", text, count=1)
        if not n:
            print("warn: pool_maxsize not found; add it under 'outgoing:' manually",
                  file=sys.stderr)

    target = args.out or args.settings
    if not args.no_backup:
        shutil.copy2(args.settings, f"{args.settings}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    open(target, "w", encoding="utf-8").write(text)
    print(f"enabled: {n_enabled}, disabled: {n_disabled} -> {target}")


if __name__ == "__main__":
    main()
