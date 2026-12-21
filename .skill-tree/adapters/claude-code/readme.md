# Provider Adapter

Provider profiles, installation destinations, detection and optional bridges reside in `.skill-tree/config/providers.json`. Shared package contracts remain canonical. Runtime support depends on the installed provider; mocked installer checks do not establish native execution.

## Claude cost comparisons

Use the source checkout explicitly. From the repository root, run
`python3 -B .skill-tree/adapters/claude-code/cost.py --help` to list installed
commands or append `--help` to a command for the input contract. Run
`python3 -B .skill-tree/adapters/claude-code/cost.py ingest < private.json`
with a UTF-8 object such as the one below. Replace the placeholder privately.

```json
{"version":1,"data":{"directory":"/absolute/private/exports","files":["events.jsonl"],"study_key":"<32 random bytes as 64 hex digits>"}}
```

All commands take the same versioned envelope. Read the result field on
exit zero. Invalid requests exit with code 2. Keep inputs and outputs on
private local storage. Use a directory with mode 0700, files with mode 0600
and a distinct secret per study. Retain the key separately until follow-up
ends. Remove private exports and the key when the evidence retention period
ends. The join map stays in memory. Keep the aggregate statistics needed for
reproduction. Never publish raw IDs, prompts, code, traces or private paths.

Ingest accepts at most 256 distinct regular files directly under one directory,
16 MiB total and 50,000 records. Use a resolved directory path. Supply
observed metadata along with the events. Preserve the effective model and
rate mapping privately. The counter order is fresh input, five-minute write,
one-hour write, cache read and output, all in tokens. The common projection
retains aggregate writes. Missing counts remain null. Inconsistent or absent
write splits prevent pricing. A CLI aggregate cannot certify per-turn tiers.
The adapter runs separately from provider selection and does not install
skills or modify profiles.
