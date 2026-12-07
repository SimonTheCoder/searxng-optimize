---
name: searxng-optimize
description: Test SearXNG search engine stability against a running instance and optimize settings.yml (enable only proven-stable engines, tune timeouts/pool). Use when a self-hosted SearXNG is slow, unstable, returning few results, or when the user asks to audit/tune/whitelist SearXNG engines or publish a sanitized config.
---

# SearXNG engine optimization

Workflow for diagnosing and stabilizing a self-hosted SearXNG instance. Scripts
live in `scripts/` relative to this skill directory; run them with `python3`
(stdlib only, no dependencies).

## Step 0 — Diagnose before changing anything

1. Locate the live config: check the container's mounts
   (`docker inspect <searxng-container> --format '{{json .Mounts}}'`); the file
   mounted at `/etc/searxng` is the one in effect (commonly `<repo>/data/settings.yml`).
2. Check container health: `docker ps`, `docker stats --no-stream`,
   `docker logs --since 1h <container> 2>&1 | tail -50`.
   - Restarts/OOM => resource problem, not an engine problem.
   - Repeated `SearxEngineCaptchaException` / HTTP 405 / timeouts => failing engines.
3. Baseline latency: time a real query:
   `curl -s -o /dev/null -w '%{http_code} %{time_total}s\n' '<base-url>/search?q=test&format=json'`
4. Look for slow fan-out causes in settings: very large `outgoing.request_timeout`
   (e.g. 30s), tiny `pool_maxsize`, hundreds of enabled engines.

## Step 1 — Scan engine stability

Run the attribution-verified scanner against the RUNNING instance:

```bash
python3 scripts/scan_engines.py \
  --settings /path/to/settings.yml \
  --base-url http://127.0.0.1:3003 \
  --rounds 2 --parallel 3 --cooldown 30 \
  --out /tmp/engine_scan.json
```

How it works and why it matters:
- It queries `<base-url>/search?q=test&format=json&engines=<name>` per engine entry.
- **Attribution check:** SearXNG silently falls back to a full search when the
  `engines=` filter matches nothing (banned/errored/not-loaded engine). Results
  from many engines (`state: mixed`) are NOT a pass — this is the main trap.
- `pure` + results>0 + exceptions==0 in ALL rounds => stable.
- Keep `--parallel` <= 4: hammering engines trips per-engine bans/CAPTCHA
  suspensions and pollutes later rounds. A container restart clears in-memory bans.
- Expect roughly 1–2 minutes per engine per round at low parallelism; for ~300
  entries run it in the background (`nohup ... &`) and poll the stderr log.

## Step 2 — Decide the whitelist

- Take `stable` from the scan JSON.
- Manually re-test important engines that scanned as `empty`/`mixed` on a FRESH
  container (bans may have been self-inflicted): restart the container, wait for
  it to come up, then re-probe a small list serially with a few seconds' sleep.
  Engines that consistently return empty from the user's egress IP (e.g. google,
  brave, startpage behind some proxies/regions) are dead for that instance —
  exclude them.
- Sanity-check the whitelist: every entry's `engine:` module must exist in the
  image (dead entries just log `can't register engine` at startup; harmless but
  noisy — pruning them is optional cleanup).

## Step 3 — Apply

```bash
python3 scripts/apply_whitelist.py \
  --settings /path/to/settings.yml \
  --scan /tmp/engine_scan.json \
  --allow-extra "bing,github" \
  --request-timeout 6.0 --pool-maxsize 50 \
  --out /tmp/settings_new.yml
```

- Recommended tuning: `request_timeout` ~6.0 (caps per-engine stalls),
  `pool_maxsize` >= 50 (avoids connection churn with many engines).
- The script backs up the original unless `--no-backup`.
- Validate before deploying: `python3 -c "import yaml; yaml.safe_load(open('/tmp/settings_new.yml'))"`.

## Step 4 — Deploy & verify

- If the data dir is root-owned and you lack sudo, copy via a root container
  using an image already present locally (registry pulls may be blocked):
  ```bash
  docker run --rm --user 0:0 --network none --entrypoint sh \
    -v /tmp:/fix:ro -v /path/to/data:/data searxng/searxng:latest \
    -c "cp /fix/settings_new.yml /data/settings.yml && chown <uid>:<gid> /data/settings.yml"
  ```
  ALWAYS pass `--entrypoint sh` — the searxng image's default entrypoint starts
  the webserver and the container will never exit.
- `docker restart <container>`, wait for boot, then verify:
  - HTTP 200 and latency back to a few seconds.
  - Log shows no error spam; result page draws from multiple engines
    (check per-result `engine` field in the JSON response).

## Step 5 — (Optional) Publish a sanitized config

Before sharing settings.yml publicly (gist/repo), redact:
- `server.secret_key` -> `"__REDACTED__"` (note: generate with `openssl rand -hex 32`)
- internal IPs/hostnames (proxy URLs, `base_url`, LAN addresses)
- any non-empty `api_key`, emails, credential-bearing URLs

Verify cleanliness: `grep -nE "<old-secret>|<old-ip>"` must return nothing.
Publish with the GitHub REST API rather than `gh gist create` if visibility
matters — `gh gist create` makes secret gists and `PATCH public=true` can be
silently ignored; instead:
`gh api --method POST /gists --input -` with `{"public": true, "files": {...}}`
in the JSON body. Confirm with an anonymous raw fetch.

## Notes

- No merge needed when the SearXNG image updates: missing keys fall back to
  built-in defaults; diff top-level sections of the image template
  (`/usr/local/searxng/searx/settings.yml` inside the container) against the
  user config to confirm nothing new appeared.
- Engine availability is egress-IP dependent: a whitelist proven for one
  network may not transfer to another. Re-scan after changing proxy/region.
