# NIGHT RUN SUMMARY

Branch: auto/night-run. Phase 5 (UML, reports) skipped by instruction.

## Tasks completed
1.1, 1.2, 2.1, 2.2, 2.3, 3.1, 3.2, 3.3, 4.1, 4.2 (each committed separately).

## Results
- pytest backend/tests/test_smart_locker.py: 16 passed (repeated 4 times, stable).
- pio run -d firmware: SUCCESS (exit 0, RAM 15.0%, Flash 79.9%).
- py_compile kiosk/app.py dashboard/app.py: exit 0; start_all.ps1 parses with 0 errors.
- benchmark_openset_iot.py: exit 0; docs/charts/benchmark_unified_results.json + 6 PNG.
  - Latency mean (n=100): AI 12.5 ms, deposit 34.1 ms, retrieve 30.0 ms, GET lockers 5.2 ms, MQTT+ACK in-process loopback 1.2 ms.
  - Open-set blind test (100 cal / 100 test identities, disjoint): AUC 0.9993, EER 0.0101, TAR@FAR1% 0.99.
  - CLAHE on dimmed images: EER 0.0070 (without) vs 0.0075 (with); AUC 0.9969 vs 0.9986; FAR at calibrated threshold 0.0047 vs 0.0155. No clear CLAHE benefit measured.

## Residual risks
- Tests were run with DATABASE_URL=sqlite:///./tmp_test_run.db because the local MySQL root account in .env rejects the login (1045 Access denied). The exact verify command without that override fails at DB setup in this environment. No credential was guessed or changed.
- Calibrated EER threshold is about 0.70 cosine distance, far above the operational FACE_DISTANCE_THRESHOLD=0.45; the 0.45 value is conservative (low FAR) and was left unchanged.
- Firmware: no timestamp freshness check (no NTP); replay protection relies on the 16-entry command_id ring buffer. Single LWT covers only locker 1; locker 2 goes offline via heartbeat timeout. Build verified, not run in Wokwi.
- pio was invoked via its full path (not on PATH).
- Plan-file rule "no git commit" conflicted with the user instruction; the user instruction was followed. Task 2.3 and 3.1 commits were staged selectively.
- LFW sample is small (3 images per identity); CLAHE result is from one synthetic dimming setting.