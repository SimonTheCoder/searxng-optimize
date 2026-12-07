# searxng-optimize

An [Agent Skill](https://agentskills.io/specification) that teaches a coding agent to diagnose, test, and stabilize a self-hosted [SearXNG](https://docs.searxng.org/) instance — and to publish a sanitized config.

Built while fixing a real SearXNG deployment that had grown to 300+ engine entries, returned stale/duplicate results, and took ~20 s per query.

## What it does

1. **Diagnose** — locate the live config via container mounts, check restarts/OOM/log spam, baseline query latency.
2. **Scan** — probe every engine entry over the JSON API with **result-attribution verification**, so engines that silently fall back to a full search (banned, errored, or not loaded) are not counted as working.
3. **Whitelist** — keep only engines that return *their own* results, with zero exceptions, in every confirmation round.
4. **Apply** — write `disabled: true` for everything else, tune `request_timeout` / `pool_maxsize`.
5. **Verify & publish** — restart, re-measure, and redact secrets before sharing.

## Contents

```
searxng-optimize/
├── SKILL.md                    # agent instructions (the full workflow)
└── scripts/
    ├── scan_engines.py         # attribution-verified engine stability scanner
    └── apply_whitelist.py      # applies a whitelist + outgoing tuning
```

## Key insight: attribution verification

SearXNG's `engines=<name>` query filter **silently degrades to a full search** when the named engine cannot run (CAPTCHA, ban, HTTP 403/405, timeout). A naive scanner then reports hundreds of "working" engines that are actually just the fallback set. `scan_engines.py` inspects the `engine` field of every returned result:

| state | meaning |
|---|---|
| `pure` | all results from the requested engine — genuine pass |
| `mixed` | results from many engines — filter did not match, **not** a pass |
| `empty` | engine ran but returned nothing (or is banned) |
| `error` | HTTP-level failure / timeout |

An engine is stable only if it is `pure`, has results, and throws no exceptions in **all** rounds.

## Usage

```bash
# 1. scan a running instance (keep parallelism low to avoid engine bans)
python3 scripts/scan_engines.py \
  --settings /path/to/settings.yml \
  --base-url http://127.0.0.1:3003 \
  --rounds 2 --parallel 3 --cooldown 30 \
  --out /tmp/engine_scan.json

# 2. apply the resulting whitelist + tuning
python3 scripts/apply_whitelist.py \
  --settings /path/to/settings.yml \
  --scan /tmp/engine_scan.json \
  --allow-extra "bing,github" \
  --request-timeout 6.0 --pool-maxsize 50
```

Both scripts are stdlib-only (no PyYAML, no requests). `apply_whitelist.py` validates usage, backs up the original, and can also strip stale `disabled: true` flags from engines that should be enabled.

## Install as a skill

```bash
git clone https://github.com/SimonTheCoder/searxng-optimize ~/.agents/skills/searxng-optimize
```

Pi (and other Agent Skills runtimes) discover it automatically via `~/.agents/skills/`; invoke with `/skill:searxng-optimize`.

## Caveats

- Engine availability is **egress-IP dependent**. A whitelist proven on one network does not transfer to another; re-scan after changing proxy or region.
- Expect roughly 1–2 minutes per engine per round at low parallelism (~300 engines ≈ 20–30 min for two rounds). Run it in the background.
- Dead `engine:` modules only produce cosmetic `can't register engine` startup errors; pruning them is optional.
- No settings merge is needed across SearXNG image updates — missing keys fall back to built-in defaults.

## License

MIT