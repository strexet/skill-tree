# Future storage qualification

**Keep the file backend.** The current JSON index loses task bodies if the Markdown disappears. The experimental database can reconstruct both files, but the client fence is incomplete. A Markdown-only validator still accepts the old document after activation. In the eight-worker local cycle the database needed 4.00 s at the median against 3.97 s for files. Neither speed nor compatibility justifies migration.

## What was measured

On 16 December 2026 on a local Apple M1 Max, Python 3.15 and SQLite WAL with FULL synchronization, four paired bursts alternated file-first and SQLite-first. Every arm began from the same empty schema 2 file image. The benchmark includes fresh interpreter and Core startup, contention, mutations, receipt handling, evidence and publication of the latest verified projection. Initial provisioning, the independent restart oracle and teardown are outside the timer. Files use the existing journal and metadata lock. SQLite uses one immediate transaction per request with a bounded wait, a fresh revision after a conflict and at most 16 attempts. The projection may coalesce overlapping requests. The private SQL projection still runs the Core file checks. SQL wait includes successful writer acquisitions and nested file locks. SQL wait excludes time spent opening connections.

Intake adds one request per worker. The cycle promotes one request, selects the task, expands the same requirements, starts the controller, checkpoints, reopens, records a static assertion with evidence, completes and finishes. A schema 2 queue allows one active run, so the file fixture uses an outer cycle lock. SQLite serializes the same unit inside the transaction. The benchmark runs a local static workflow without product builds, model calls, remote publication or a general multi-run SQL controller. IDs, clocks and concurrent ordering may vary. Each burst checks the exact set of titles, multiplicity, dispositions, criteria, evidence bytes and restart state. The independent contention test replays accepted order against Core.

## Observations

Latencies and waits are milliseconds, shown as median / nearest-rank p95. Rates divide verified operations by total burst wall time. First counts operations without a revision retry. Bytes are median apparent file sizes after closing, including retained exports. The two arms have different retention costs. All 208 requests passed the semantic oracle with zero terminal failures.

| Workload | Workers | Backend | n | Time | Wait | Ops/s | First | Retries | Bytes |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| intake | 1 | file | 4 | 289.779 / 295.787 | 0.135 / 0.147 | 3.45 | 4 | 0 | 1879 |
| intake | 1 | sqlite | 4 | 279.404 / 283.006 | 0.082 / 0.093 | 3.59 | 4 | 0 | 46935 |
| intake | 4 | file | 16 | 506.902 / 705.083 | 154.44 / 315.384 | 6.2 | 16 | 0 | 3880 |
| intake | 4 | sqlite | 16 | 340.594 / 405.758 | 49.978 / 109.193 | 10.07 | 4 | 15 | 56574 |
| intake | 8 | file | 32 | 488.5 / 1028.983 | 105.172 / 515.578 | 9.62 | 32 | 0 | 6551 |
| intake | 8 | sqlite | 32 | 417.17 / 576.712 | 90.748 / 260.042 | 14.0 | 5 | 31 | 99250 |
| cycle | 1 | file | 4 | 1011.648 / 1026.218 | 1.345 / 1.421 | 0.99 | 4 | 0 | 6550 |
| cycle | 1 | sqlite | 4 | 1045.515 / 1047.793 | 1.202 / 1.333 | 0.96 | 4 | 0 | 63856 |
| cycle | 4 | file | 16 | 2272.747 / 3556.916 | 1239.652 / 2507.38 | 1.13 | 16 | 0 | 20719 |
| cycle | 4 | sqlite | 16 | 2302.941 / 3719.255 | 1234.598 / 2537.901 | 1.12 | 4 | 12 | 144498 |
| cycle | 8 | file | 32 | 3971.639 / 6942.73 | 2845.821 / 5790.372 | 1.16 | 32 | 0 | 39611 |
| cycle | 8 | sqlite | 32 | 4002.818 / 7115.407 | 2889.671 / 5974.507 | 1.14 | 4 | 31 | 315412 |

Each number below is a paired burst median difference in milliseconds, SQLite minus file. The four observations show between-burst variability. Four independent bursts provide limited precision. Worker observations within a burst share the same queue and cannot serve as independent repetitions. Under an independent symmetric null, even four differences of one sign have a two-sided sign-test probability of 2/16. The host was shared and some compatibility tests overlapped the last burst.

| Workload | Workers | Pair 1 | Pair 2 | Pair 3 | Pair 4 |
| --- | ---: | ---: | ---: | ---: | ---: |
| intake | 1 | -10.691 | -5.979 | -5.885 | -23.102 |
| intake | 4 | -221.092 | -129.542 | -133.064 | -129.824 |
| intake | 8 | -365.193 | 48.564 | -31.046 | -55.128 |
| cycle | 1 | 31.12 | 36.8 | 39.795 | 21.39 |
| cycle | 4 | 83.41 | -27.232 | 66.591 | -34.55 |
| cycle | 8 | 12.735 | -44.081 | 116.628 | 173.34 |

## Changes that can ship independently

On a separate 4,608-file fixture the reference full scan took 99.226 ms at median and the new traversal took 4.867 ms over 15 scans each. Fresh CLI bursts repeated three times per level gave the following results. All 156 operations succeeded once. The measurement compares walkers with the same queue behavior. The larger fixture and separate process setup explain why manifest times differ from the storage comparison.

| Workers | Intake median, old to new (ms) | Checkpoint median, old to new (ms) |
| ---: | ---: | ---: |
| 1 | 608 to 505 | 616 to 530 |
| 4 | 940 to 687 | 948 to 748 |
| 8 | 1236 to 887 | 1281 to 932 |

At eight workers the observed throughput moved from 4.08 to 6.35 intakes per second and from 4.01 to 6.05 checkpoints per second. A separate small eight-writer instrumentation run observed 158 ms median wait and 16 ms median hold. Per-attempt observations are opt-in. The latency distributions include host scheduling. Neither fixture predicts a production percentile.

For one accepted seven-member discovery with two complete expansions of the selected task, three controlled replays measured 5,653 detailed versus 1,890 compact input tokens per acceptance with tiktoken 0.14.0 and o200k_base. The saving was 66.6% for the measured exchange. Selection, tie order, external dependency expansion and acceptance text were checked, including rejection after drift. The saving requires explicit compact discovery and subsequent expansion. Both storage arms use equivalent context. Actual host input, output, cached tokens per accepted operation and model answer quality remain unknown for both workloads. The measured quality signal is deterministic contract fidelity.

## Compatibility and recovery

The entries in [the inventory](consumers.json) map to the case outcomes below. The inventory check imports every source entry or verifies generated packages and fails on unmatched access. Module loading establishes packaging only. Checks exercise the shared boundary listed for each case. Each unqualified specialized operation is an adoption blocker. No native SQLite support is inferred from reading a recovered file.

| Case | File and recovery observation | Active database blocker |
| --- | --- | --- |
| core | Selection, dependency closure, overview, receipts, static cycle and restart agree on recovered files. | Ordinary Core rejects the generation sentinel. The pilot has no general controller dispatch. |
| worktrees | A linked worktree resolves the original queue after rollback. Checkpoints, events and exclusive tokens survive projection. | A file locator cannot designate an SQL transaction. Stopped runs still require profile admission. |
| validation | Strict validation and exact priority selection read recovered bytes. | Reproduce stale success by replacing only future.json with schema 999. The Markdown validator still succeeds. |
| director | The canonical queue reader accepts matching schema 3 and locator IDs after recovery. | The same reader rejects the sentinel. Specialized planning, repair and remote operations cannot be qualified beyond the common prerequisite. |
| plugins | The processing attachment check preserves unchanged requirements. Separate processing tests exercise ordinary dispatch and holds. | Hooks have no transaction spanning the file watch and the SQL commit. No live plugin effect was requested. |
| publication | The PR profile reader obtains identical navigation bytes. Separate offline tests check target refresh and lost responses. | Publication and local navigation still require file-backed guards. No provider effect is included in the laboratory. |
| updater | A real prior package upgraded and rolled back after a new write. The upgrade test identifies whether the pinned object or synthetic fallback was available. | The migration is a rehearsal. Coordinated checkpoints still read the original queue file. No installed backend switch is registered. |
| installed | General, web, Unity and Director, each standalone and shared, returned the same task status before and after export. | All eight current packages reject the sentinel. Old package intake also fails through the linked checkout. |
| research | Existing paired-latency and isolated-fixture tests pass on files. The pilot produces the raw records below. | Historical file analysis still needs an export. No adoption credit for unexecuted external agent evaluations. |

### Recovery limits

The codec verifies exact raw paths, logical indexes and normalized rows on trusted disposable copies. Ten forced process exits cover writes, receipts, publication and acknowledgement. Before commit the previous revision is visible. After commit the matching operation returns the recorded receipt. Publication can be rebuilt from the latest complete image, and a mismatched existing export stops recovery. A process exit cannot release a resource. The test host must observe cleanup of the exact lease.

The pinned 0.16.6 package was available for the qualification run. The real 0.17.1 installer, both locks, verified backups, a single setup receipt and a generation-specific legacy fence were exercised. An interruption after the fence leaves neither side writable until journal recovery completes. On rollback SQL closes first. The verified latest state file is restored last. Induction over the recorded transitions gives at most one cooperating writer path. Twenty before/after interruptions on schema 2 use exceptions and normal lock cleanup. Schema 3 covers a stopped linked run. Abrupt machine loss, externally retained locks, hostile writers and arbitrary downgrades remain unqualified. See [invariants](invariants.md) for proof assumptions and counterexamples.

## Reproduction

Run from the repository root in an isolated checkout. The default tests need Python and Node. The optional tokenizer command requires the local encoding data and tiktoken.

```sh
FUTURE_FILES=4608 FUTURE_REPEATS=3 python3 -B .skill-tree/tests/test-future-manifest-contention.py
python3 -B .skill-tree/tests/test-future-context-fidelity.py
python3 -B .skill-tree/tests/test-future-writer-observations.py
python3 -B .skill-tree/tests/test-future-storage-roundtrip.py
python3 -B .skill-tree/tests/test-future-sqlite-transactions.py
node --test .skill-tree/tests/test-future-sqlite-upgrade.js
python3 -B .skill-tree/tests/test-future-storage-qualification.py
python3 -B .skill-tree/examples/performance/future-storage/compare.py --repeats 4
python3 -B - <<'PYTHON'
import runpy, tiktoken
case = runpy.run_path('.skill-tree/tests/test-future-context-fidelity.py')['Fidelity']()
case.setUp()
try:
    encoding = tiktoken.get_encoding('o200k_base')
    print(case.replay(lambda text: len(encoding.encode_ordinary(text))))
finally:
    case.doCleanups()
PYTHON
```

<details>
<summary>Paired raw measurements in worker-index order</summary>

```json
[{"workload":"intake","workers":1,"seed":"7bdc0c2fc5eeda3df7e2954da36fcba90db7970423248e68acfd47f1d063f6ee","pairs":[{"file":{"rows":[{"ms":293.697,"retries":0,"wait_ms":0.147}],"seconds":0.293856,"bytes":1879},"sqlite":{"rows":[{"ms":283.006,"retries":0,"wait_ms":0.089}],"seconds":0.28317,"bytes":46935}},
{"sqlite":{"rows":[{"ms":279.882,"retries":0,"wait_ms":0.074}],"seconds":0.280064,"bytes":46935},"file":{"rows":[{"ms":285.861,"retries":0,"wait_ms":0.142}],"seconds":0.285984,"bytes":1879}},
{"file":{"rows":[{"ms":284.811,"retries":0,"wait_ms":0.107}],"seconds":0.284954,"bytes":1879},"sqlite":{"rows":[{"ms":278.926,"retries":0,"wait_ms":0.093}],"seconds":0.27905,"bytes":46935}},
{"sqlite":{"rows":[{"ms":272.685,"retries":0,"wait_ms":0.076}],"seconds":0.2728,"bytes":46935},"file":{"rows":[{"ms":295.787,"retries":0,"wait_ms":0.127}],"seconds":0.295941,"bytes":1879}}]},
{"workload":"intake","workers":4,"seed":"7bdc0c2fc5eeda3df7e2954da36fcba90db7970423248e68acfd47f1d063f6ee","pairs":[{"file":{"rows":[{"ms":390.393,"retries":0,"wait_ms":0.131},
{"ms":604.815,"retries":0,"wait_ms":207.54},
{"ms":500.087,"retries":0,"wait_ms":103.488},
{"ms":705.083,"retries":0,"wait_ms":309.744}],"seconds":0.705183,"bytes":3880},"sqlite":{"rows":[{"ms":350.135,"retries":1,"wait_ms":60.658},
{"ms":405.758,"retries":2,"wait_ms":109.193},
{"ms":312.583,"retries":1,"wait_ms":22.495},
{"ms":288.28,"retries":0,"wait_ms":0.079}],"seconds":0.405876,"bytes":56574}},
{"sqlite":{"rows":[{"ms":285.965,"retries":0,"wait_ms":0.091},
{"ms":350.646,"retries":2,"wait_ms":62.173},
{"ms":310.29,"retries":1,"wait_ms":22.152},
{"ms":386.098,"retries":1,"wait_ms":96.23}],"seconds":0.386247,"bytes":56574},"file":{"rows":[{"ms":406.303,"retries":0,"wait_ms":101.586},
{"ms":303.353,"retries":0,"wait_ms":0.123},
{"ms":513.718,"retries":0,"wait_ms":208.853},
{"ms":621.508,"retries":0,"wait_ms":314.924}],"seconds":0.621635,"bytes":3880}},
{"file":{"rows":[{"ms":620.269,"retries":0,"wait_ms":315.384},
{"ms":409.903,"retries":0,"wait_ms":105.363},
{"ms":514.746,"retries":0,"wait_ms":208.118},
{"ms":299.518,"retries":0,"wait_ms":0.148}],"seconds":0.620369,"bytes":3880},"sqlite":{"rows":[{"ms":392.207,"retries":1,"wait_ms":95.578},
{"ms":285.491,"retries":0,"wait_ms":0.082},
{"ms":351.275,"retries":1,"wait_ms":61.607},
{"ms":307.247,"retries":1,"wait_ms":21.963}],"seconds":0.392304,"bytes":56574}},
{"sqlite":{"rows":[{"ms":404.588,"retries":2,"wait_ms":100.319},
{"ms":289.966,"retries":0,"wait_ms":0.081},
{"ms":331.054,"retries":1,"wait_ms":39.298},
{"ms":359.606,"retries":1,"wait_ms":66.034}],"seconds":0.404712,"bytes":56574},"file":{"rows":[{"ms":528.549,"retries":0,"wait_ms":203.517},
{"ms":320.075,"retries":0,"wait_ms":0.124},
{"ms":421.758,"retries":0,"wait_ms":102.126},
{"ms":635.109,"retries":0,"wait_ms":309.997}],"seconds":0.635244,"bytes":3880}}]},
{"workload":"intake","workers":8,"seed":"7bdc0c2fc5eeda3df7e2954da36fcba90db7970423248e68acfd47f1d063f6ee","pairs":[{"file":{"rows":[{"ms":1028.983,"retries":0,"wait_ms":515.578},
{"ms":925.715,"retries":0,"wait_ms":409.183},
{"ms":711.05,"retries":0,"wait_ms":205.111},
{"ms":519.072,"retries":0,"wait_ms":0.135},
{"ms":597.006,"retries":0,"wait_ms":102.462},
{"ms":504.366,"retries":0,"wait_ms":0.115},
{"ms":811.332,"retries":0,"wait_ms":312.874},
{"ms":1136.493,"retries":0,"wait_ms":627.371}],"seconds":1.143775,"bytes":6551},"sqlite":{"rows":[{"ms":330.163,"retries":0,"wait_ms":1.351},
{"ms":509.664,"retries":1,"wait_ms":192.865},
{"ms":355.559,"retries":1,"wait_ms":41.102},
{"ms":304.168,"retries":0,"wait_ms":0.081},
{"ms":550.576,"retries":2,"wait_ms":235.733},
{"ms":416.857,"retries":1,"wait_ms":90.142},
{"ms":456.875,"retries":1,"wait_ms":146.35},
{"ms":375.139,"retries":2,"wait_ms":71.953}],"seconds":0.550707,"bytes":99250}},
{"sqlite":{"rows":[{"ms":459.083,"retries":0,"wait_ms":147.957},
{"ms":422.426,"retries":1,"wait_ms":94.376},
{"ms":390.125,"retries":1,"wait_ms":66.989},
{"ms":365.308,"retries":1,"wait_ms":41.154},
{"ms":516.616,"retries":1,"wait_ms":195.519},
{"ms":337.173,"retries":1,"wait_ms":1.337},
{"ms":576.712,"retries":1,"wait_ms":254.315},
{"ms":438.79,"retries":1,"wait_ms":122.469}],"seconds":0.576949,"bytes":97371},"file":{"rows":[{"ms":409.788,"retries":0,"wait_ms":101.51},
{"ms":545.897,"retries":0,"wait_ms":204.763},
{"ms":354.3,"retries":0,"wait_ms":0.114},
{"ms":645.275,"retries":0,"wait_ms":307.819},
{"ms":315.769,"retries":0,"wait_ms":0.121},
{"ms":327.709,"retries":0,"wait_ms":0.096},
{"ms":347.883,"retries":0,"wait_ms":0.123},
{"ms":434.838,"retries":0,"wait_ms":102.016}],"seconds":0.648541,"bytes":6551}},
{"file":{"rows":[{"ms":343.035,"retries":0,"wait_ms":0.158},
{"ms":423.998,"retries":0,"wait_ms":105.305},
{"ms":757.241,"retries":0,"wait_ms":415.455},
{"ms":537.267,"retries":0,"wait_ms":204.808},
{"ms":440.501,"retries":0,"wait_ms":105.218},
{"ms":324.109,"retries":0,"wait_ms":0.115},
{"ms":313.026,"retries":0,"wait_ms":0.126},
{"ms":644.074,"retries":0,"wait_ms":310.61}],"seconds":0.761094,"bytes":6551},"sqlite":{"rows":[{"ms":417.482,"retries":1,"wait_ms":91.354},
{"ms":354.442,"retries":1,"wait_ms":39.806},
{"ms":297.102,"retries":0,"wait_ms":0.079},
{"ms":323.156,"retries":1,"wait_ms":22.738},
{"ms":580.622,"retries":1,"wait_ms":262.746},
{"ms":384.925,"retries":1,"wait_ms":58.427},
{"ms":505.164,"retries":1,"wait_ms":204.501},
{"ms":448.716,"retries":1,"wait_ms":149.043}],"seconds":0.580867,"bytes":99250}},
{"sqlite":{"rows":[{"ms":426.035,"retries":1,"wait_ms":95.175},
{"ms":391.309,"retries":2,"wait_ms":84.234},
{"ms":347.021,"retries":1,"wait_ms":22.149},
{"ms":511.656,"retries":2,"wait_ms":210.032},
{"ms":458.571,"retries":1,"wait_ms":146.441},
{"ms":300.799,"retries":0,"wait_ms":0.11},
{"ms":572.728,"retries":1,"wait_ms":260.042},
{"ms":326.74,"retries":1,"wait_ms":10.158}],"seconds":0.577965,"bytes":99250},"file":{"rows":[{"ms":472.633,"retries":0,"wait_ms":105.125},
{"ms":343.389,"retries":0,"wait_ms":0.139},
{"ms":669.657,"retries":0,"wait_ms":311.126},
{"ms":358.124,"retries":0,"wait_ms":0.093},
{"ms":354.336,"retries":0,"wait_ms":0.111},
{"ms":454.968,"retries":0,"wait_ms":105.278},
{"ms":769.244,"retries":0,"wait_ms":406.286},
{"ms":563.879,"retries":0,"wait_ms":209.296}],"seconds":0.774033,"bytes":6551}}]},
{"workload":"cycle","workers":1,"seed":"7bdc0c2fc5eeda3df7e2954da36fcba90db7970423248e68acfd47f1d063f6ee","pairs":[{"file":{"rows":[{"ms":1012.302,"retries":0,"wait_ms":1.242}],"seconds":1.012472,"bytes":6550},"sqlite":{"rows":[{"ms":1043.422,"retries":0,"wait_ms":1.333}],"seconds":1.043548,"bytes":63856}},
{"sqlite":{"rows":[{"ms":1047.793,"retries":0,"wait_ms":1.124}],"seconds":1.047957,"bytes":63856},"file":{"rows":[{"ms":1010.993,"retries":0,"wait_ms":1.421}],"seconds":1.011157,"bytes":6550}},
{"file":{"rows":[{"ms":1002.965,"retries":0,"wait_ms":1.311}],"seconds":1.003097,"bytes":6550},"sqlite":{"rows":[{"ms":1042.76,"retries":0,"wait_ms":1.2}],"seconds":1.042917,"bytes":63856}},
{"sqlite":{"rows":[{"ms":1047.608,"retries":0,"wait_ms":1.204}],"seconds":1.047751,"bytes":63856},"file":{"rows":[{"ms":1026.218,"retries":0,"wait_ms":1.38}],"seconds":1.02639,"bytes":6550}}]},
{"workload":"cycle","workers":4,"seed":"7bdc0c2fc5eeda3df7e2954da36fcba90db7970423248e68acfd47f1d063f6ee","pairs":[{"file":{"rows":[{"ms":1860.429,"retries":0,"wait_ms":827.091},
{"ms":2677.401,"retries":0,"wait_ms":1658.31},
{"ms":3556.916,"retries":0,"wait_ms":2507.38},
{"ms":1049.171,"retries":0,"wait_ms":1.409}],"seconds":3.557018,"bytes":20719},"sqlite":{"rows":[{"ms":1945.331,"retries":1,"wait_ms":874.541},
{"ms":2759.319,"retries":1,"wait_ms":1704.326},
{"ms":3719.255,"retries":1,"wait_ms":2537.901},
{"ms":1049.544,"retries":0,"wait_ms":1.275}],"seconds":3.719355,"bytes":144498}},
{"sqlite":{"rows":[{"ms":1815.301,"retries":1,"wait_ms":773.713},
{"ms":2660.551,"retries":1,"wait_ms":1594.655},
{"ms":1038.329,"retries":0,"wait_ms":1.211},
{"ms":3517.396,"retries":1,"wait_ms":2444.225}],"seconds":3.517551,"bytes":144498},"file":{"rows":[{"ms":3512.127,"retries":0,"wait_ms":2482.729},
{"ms":2687.373,"retries":0,"wait_ms":1659.588},
{"ms":1842.943,"retries":0,"wait_ms":826.028},
{"ms":1025.742,"retries":0,"wait_ms":1.471}],"seconds":3.512233,"bytes":20719}},
{"file":{"rows":[{"ms":2690.8,"retries":0,"wait_ms":1652.213},
{"ms":1029.502,"retries":0,"wait_ms":1.282},
{"ms":3521.232,"retries":0,"wait_ms":2489.904},
{"ms":1853.432,"retries":0,"wait_ms":821.85}],"seconds":3.524693,"bytes":20719},"sqlite":{"rows":[{"ms":1926.709,"retries":1,"wait_ms":861.203},
{"ms":3595.497,"retries":1,"wait_ms":2514.689},
{"ms":1073.887,"retries":0,"wait_ms":1.24},
{"ms":2750.705,"retries":1,"wait_ms":1690.542}],"seconds":3.595588,"bytes":144498}},
{"sqlite":{"rows":[{"ms":3513.044,"retries":1,"wait_ms":2434.787},
{"ms":1044.844,"retries":0,"wait_ms":1.154},
{"ms":1840.594,"retries":1,"wait_ms":777.094},
{"ms":2668.938,"retries":1,"wait_ms":1603.071}],"seconds":3.513144,"bytes":144498},"file":{"rows":[{"ms":1868.094,"retries":0,"wait_ms":822.641},
{"ms":1051.801,"retries":0,"wait_ms":1.357},
{"ms":2710.538,"retries":0,"wait_ms":1660.85},
{"ms":3543.05,"retries":0,"wait_ms":2490.373}],"seconds":3.543209,"bytes":20719}}]},
{"workload":"cycle","workers":8,"seed":"7bdc0c2fc5eeda3df7e2954da36fcba90db7970423248e68acfd47f1d063f6ee","pairs":[{"file":{"rows":[{"ms":6091.226,"retries":0,"wait_ms":4970.346},
{"ms":5263.413,"retries":0,"wait_ms":4118.606},
{"ms":1939.756,"retries":0,"wait_ms":820.94},
{"ms":4424.564,"retries":0,"wait_ms":3301.638},
{"ms":1130.291,"retries":0,"wait_ms":1.369},
{"ms":6942.73,"retries":0,"wait_ms":5790.372},
{"ms":2775.04,"retries":0,"wait_ms":1655.534},
{"ms":3615.232,"retries":0,"wait_ms":2476.896}],"seconds":6.942862,"bytes":39611},"sqlite":{"rows":[{"ms":4451.943,"retries":1,"wait_ms":3350.179},
{"ms":6142.441,"retries":1,"wait_ms":5010.052},
{"ms":6996.511,"retries":2,"wait_ms":5879.576},
{"ms":1947.042,"retries":1,"wait_ms":869.025},
{"ms":3613.323,"retries":1,"wait_ms":2518.554},
{"ms":5279.509,"retries":1,"wait_ms":4182.112},
{"ms":1077.522,"retries":0,"wait_ms":1.17},
{"ms":2785.654,"retries":1,"wait_ms":1689.044}],"seconds":6.996636,"bytes":315412}},
{"sqlite":{"rows":[{"ms":6857.752,"retries":1,"wait_ms":5756.982},
{"ms":1883.667,"retries":1,"wait_ms":775.872},
{"ms":2685.692,"retries":1,"wait_ms":1608.747},
{"ms":4335.825,"retries":1,"wait_ms":3246.755},
{"ms":6012.307,"retries":1,"wait_ms":4913.221},
{"ms":3514.014,"retries":1,"wait_ms":2421.64},
{"ms":5183.1,"retries":1,"wait_ms":4063.5},
{"ms":1066.566,"retries":0,"wait_ms":1.153}],"seconds":6.85786,"bytes":315412},"file":{"rows":[{"ms":6039.671,"retries":0,"wait_ms":4972.01},
{"ms":6873.331,"retries":0,"wait_ms":5796.751},
{"ms":4390.624,"retries":0,"wait_ms":3313.278},
{"ms":5212.262,"retries":0,"wait_ms":4142.492},
{"ms":1058.326,"retries":0,"wait_ms":1.3},
{"ms":3547.377,"retries":0,"wait_ms":2492.813},
{"ms":1880.085,"retries":0,"wait_ms":828.258},
{"ms":2700.836,"retries":0,"wait_ms":1657.013}],"seconds":6.873454,"bytes":39611}},
{"file":{"rows":[{"ms":1873.763,"retries":0,"wait_ms":827.542},
{"ms":6035.613,"retries":0,"wait_ms":4966.757},
{"ms":1058.206,"retries":0,"wait_ms":1.288},
{"ms":3542.111,"retries":0,"wait_ms":2481.693},
{"ms":2709.019,"retries":0,"wait_ms":1653.952},
{"ms":4355.112,"retries":0,"wait_ms":3315.217},
{"ms":6843.669,"retries":0,"wait_ms":5789.013},
{"ms":5194.098,"retries":0,"wait_ms":4137.374}],"seconds":6.853166,"bytes":39611},"sqlite":{"rows":[{"ms":5332.713,"retries":1,"wait_ms":4196.827},
{"ms":4481.918,"retries":1,"wait_ms":3358.913},
{"ms":1966.565,"retries":1,"wait_ms":872.297},
{"ms":1129.209,"retries":0,"wait_ms":1.166},
{"ms":3648.562,"retries":1,"wait_ms":2516.885},
{"ms":2817.0,"retries":1,"wait_ms":1697.372},
{"ms":6188.667,"retries":1,"wait_ms":5019.204},
{"ms":7115.407,"retries":2,"wait_ms":5974.507}],"seconds":7.115541,"bytes":315412}},
{"sqlite":{"rows":[{"ms":2835.153,"retries":1,"wait_ms":1704.006},
{"ms":6297.654,"retries":1,"wait_ms":5137.431},
{"ms":1984.098,"retries":1,"wait_ms":863.112},
{"ms":7163.415,"retries":2,"wait_ms":6007.207},
{"ms":5388.058,"retries":1,"wait_ms":4184.097},
{"ms":4510.295,"retries":1,"wait_ms":3372.697},
{"ms":3669.812,"retries":1,"wait_ms":2532.586},
{"ms":1112.092,"retries":0,"wait_ms":1.242}],"seconds":7.165405,"bytes":315412},"file":{"rows":[{"ms":1113.463,"retries":0,"wait_ms":1.351},
{"ms":6025.706,"retries":0,"wait_ms":4869.573},
{"ms":6963.625,"retries":0,"wait_ms":5701.49},
{"ms":2688.345,"retries":0,"wait_ms":1559.339},
{"ms":5169.945,"retries":0,"wait_ms":4034.966},
{"ms":4328.045,"retries":0,"wait_ms":3198.829},
{"ms":3505.383,"retries":0,"wait_ms":2373.952},
{"ms":1919.777,"retries":0,"wait_ms":729.08}],"seconds":6.963743,"bytes":39611}}]}]
```

</details>
