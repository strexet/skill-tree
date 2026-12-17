# Document Rules

All Skill Tree-owned prose uses English. Exact identifiers, API symbols, file paths and code retain required syntax. Informal task requests become concise English intent without altering constraints.

Live documents describe current project entities, responsibilities, behavior and limitations declaratively. Planned outcomes reside in future.md. Remove historical commentary, previous-version comparisons and changelog narratives from live documents. Structured history records remain permitted evidence.

Name the subject and avoid ambiguous references. A named entity can carry a reflexive emphasis or supply a nearby object reference within a clause. For example, `The report check itself`, `Read the records and sort them` and `Remove the strings without their paths` have local subjects or objects. A demonstrative followed by a named entity such as `this branch` is clear. Standalone subjects such as `It fails` still require an explicit entity. Current source evidence outranks stale documentation. Mark unknown facts and validation gaps explicitly.

The validator preserves source coordinates while masking literal `I/O` and single-line quotations in paired guillemets. Unquoted prose and text after an unclosed opening guillemet remain subject to language checks. Context checks use local grammatical patterns. Reviewers verify meaning and resolve unclear references.

Use lowercase kebab-case owned filenames/directories. Required discovery filenames, package manifests and technical identifiers retain prescribed spelling. Keep one canonical owner for each contract. Avoid repeated instructions, empty sections and speculative detail.

The document validator reports rule, severity, file, line, column and offending source excerpt. Definite language, naming, personal-pronoun and historical-narrative violations are errors. Potentially ambiguous demonstratives and unquoted title-case labels receive review warnings; grammatical relative/complement clauses containing `that` and current-purpose constructions such as `may be used to` remain valid. Quoted labels, code, identifiers, comments and link destinations retain exact syntax. Default prose lint fails on errors; `--warnings-as-errors` and strict repository checks also fail on warnings. Source review resolves warning context and remains required for semantic correctness and English prose beyond character checks.

## Research document batches

Run the file validator once for ordered research paths from one checkout, revision, policy and current check. Keep an immediate check at the first required feedback point. Separate distinct attempts, worktrees, revisions and strictness settings. The CLI produces diagnostics only. A batch grants no receipt reuse across boundaries. In-memory prose checks remain appropriate for generated text before a file exists. File validation also checks names and read failures.

```sh
python3 .skill-tree/common/scripts/validate-document-rules.py research/one.md research/two.md
python3 .skill-tree/common/scripts/validate-document-rules.py --warnings-as-errors --compact research/one.md research/two.md
```

Schema 1 stores the strict flag, exit status, path table and rule table. Each rule holds the rule ID, severity and message. Each ordered `files` entry pairs a zero-based path index with rows of rule index, line, column and excerpt. Lines and columns start at one. Empty groups preserve clean files and repeated paths retain separate groups. Directory expansion visits sorted Markdown files. Paths under `fixtures` and `artifacts` remain excluded. Call `decode_compact(json.loads(stdout))` from the validator module for the normal diagnostics, summaries and verdict. Reject a mismatched exit status.

Four alternating local trials used `research-00.md` through `research-65.md`, each with the heading `# Observation N`, a blank line and two lines of `This example records those results.` with a final newline. All modes yielded 264 identical ordered warnings and zero errors. The timings cover subprocess execution and JSON parsing. The compact round trip ran separately. Host token counts remain unknown.

| Mode | Processes | Seconds, range | Median seconds | Output bytes |
| --- | ---: | --- | ---: | ---: |
| Individual | 66 | 2.287–2.370 | 2.293 | 78276 |
| Batch | 1 | 0.039–0.042 | 0.0405 | 73336 |
| Compact batch | 1 | 0.037–0.041 | 0.0395 | 5992 |
