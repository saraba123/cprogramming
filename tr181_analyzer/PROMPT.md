# Prompt: build an offline rule-based TR-181 device health analyzer

Paste everything below the line into your AI coding assistant.

---

## Role
You are a senior embedded/networking software engineer experienced with TR-069/TR-181 data models, RDK-B / residential gateway platforms, and building small, dependency-free services.

## Goal
Build an **offline, rule-based health analyzer** for TR-181 device statistics. Devices POST their stats to an HTTP server. The server analyzes each report with a **configurable rule file** and returns a human-readable health summary per area: Ethernet, Wi-Fi and Cellular.

## Hard constraints
1. **No AI/ML models and no external network calls.** The server cannot reach any cloud service, and open-source models are prohibited. All "intelligence" must be deterministic rules plus templated text.
2. **Python 3 standard library only** (http.server, json, re, argparse). No pip installs.
3. **The rules live in an external JSON file** (`rules.json`). Changing thresholds or adding checks must NOT require code changes. Support a hot reload endpoint (`POST /reload`) so no restart is needed.
4. Must run on a modest Linux box. Use no more than ~50 MB RAM and no databases.
5. Never crash on bad input. Malformed JSON, missing parameters, wrong types, or oversized bodies must return a clear 4xx error and the server must keep running.

## Input format
JSON posted to `POST /report`. Device ID comes from `X-Device-Id` header or a `device_id` field. Stats are dotted TR-181 paths, flat or nested (flatten nested input):
```json
{"device_id": "gw-01",
 "stats": {
  "Device.Ethernet.Interface.1.Status": "Up",
  "Device.Ethernet.Interface.1.Stats.ErrorsReceived": 2,
  "Device.WiFi.Radio.1.Status": "Up",
  "Device.WiFi.AccessPoint.1.AssociatedDeviceNumberOfEntries": 4,
  "Device.Cellular.Interface.1.Status": "Up",
  "Device.Cellular.Interface.1.RSSI": -101,
  "Device.Cellular.Interface.1.USIM.Status": "Available"
 }}
```

## Rule engine requirements
- Each rule has: `id`, `path` (supports `*` wildcard for one instance segment), `op` (eq, ne, gt, gte, lt, lte, in, not_in), `value`, `severity` (WARNING | CRITICAL), `message` template using `{instance}`, `{value}`, `{path}`.
- A rule **fires when its condition is NOT met** (the rule describes the healthy state).
- Numeric strings must be compared as numbers (`"35"` vs `35`). Fall back to string comparison for eq/ne on mixed types.
- Optional `group` field: when several rules in a group fire for the same instance (e.g. warning at 70% and critical at 90%), report only the worst severity.
- A `facts` list per section produces summary figures (aggregations: count, count_eq, sum, min, max, first), e.g. "ports up: 1 of 2", "clients: 6".
- A section with no data reports `NO_DATA`; a missing individual parameter is skipped, not an error.

## Rules to implement (starting point, thresholds configurable)
**Ethernet:** link status must be Up; ErrorsReceived/ErrorsSent below 100; DiscardPacketsReceived below 500.
**Wi-Fi:** radio status Up (CRITICAL if not); channel utilization WARNING at 70%, CRITICAL at 90%; clients per AP at most 32; SSID transmit errors below 100.
**Cellular:** interface Status Up (CRITICAL if not, i.e. not registered/connected); USIM status Available; RSSI WARNING below -95 dBm, CRITICAL below -110 dBm; report access technology (LTE/5G).
Use a clearly marked placeholder for vendor-specific parameters (e.g. `X_VENDOR_ChannelUtilization`) and say so in the README.

## Output
`POST /report` returns JSON with: `overall` (OK | WARNING | CRITICAL), per-section `status`, `issues[]` (rule, severity, path, instance, value, message), `facts{}`, and one `summary` sentence such as:
`Overall: WARNING. Ethernet WARNING: port 2 is Down (ports up: 1, ports total: 2) | WiFi healthy (clients: 6, max channel utilization %: 35) | Cellular healthy`

Other endpoints: `GET /summary/<device_id>` (add `?format=text` for plain text), `GET /devices`, `POST /reload`.
Persist every report plus its analysis as a timestamped JSON file under `data/`. Validate device IDs against `^[A-Za-z0-9_.-]{1,64}$` to prevent path traversal. Limit request bodies to 5 MB.

## Deliverables
1. `server.py` (HTTP layer), `analyzer.py` (rule engine, no HTTP code), `rules.json`, `sample_report.json`, `README.md`.
2. Keep the engine pure and testable: `analyze(report, rules) -> dict`.
3. A `test_analyzer.py` using `unittest` covering: healthy report, down link, wildcard instances, numeric-string comparison, grouped severity, missing section, malformed input.
4. README with run instructions and a `curl` example.

## Process
- First restate the design in 5-8 bullets and list any assumptions about parameter names. Then write the code.
- Run the tests and a live `curl` against the server before declaring it done. Show the real output.
- Do not add features I did not ask for (no auth, no database, no web UI) but list optional next steps at the end, such as per-device anomaly baselines and trend tracking.
