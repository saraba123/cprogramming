# TR-181 device stats analyzer

Rule-based health analyzer for TR-181 stats (Device.Ethernet, Device.WiFi, Device.Cellular).
Standard-library Python 3 only.

- `server.py`   - HTTP server: `POST /report`, `GET /summary/<id>`, `GET /devices`, `POST /reload`
- `analyzer.py` - rule engine
- `rules.json`  - editable thresholds/rules (reload with `POST /reload`)
- `sample_report.json` - example report

```
python3 server.py --port 8080
curl -X POST localhost:8080/report --data @sample_report.json
curl "localhost:8080/summary/gw-01?format=text"
```

Note: the Wi-Fi channel utilization path is vendor-specific; thresholds are starting guesses.
