# Controlled updates

## Installed operations

By default, `director-package-update.py update-preview` preserves the installed operations on every provider. To include every operation supported by the selected release and flavor, explicitly name each receiving project in `complete`. Use `director` for the Director service. A request can cover a subset of the projects in the release plan.

```json
{"projects":["product","pilot"],"complete":["director","product"]}
```

The example keeps the pilot selection. The preview and status show each proposed addition by provider, operation name and path. The approved operation ID and seal cover the full selection, including additions. Activation verifies the original approved selection during recovery. Rollback restores the previous owned installation. An unknown provider, unexpected path or unowned destination stops expansion. The selection grants no new provider, bridge, plugin or hidden installation.

## Inherited installation on a paused legacy worktree

A registered legacy worktree can contain a committed profile for a former location. An explicit migration binds the receiving branch, HEAD, run, queue and profile digests. The old location must be absent. The canonical registration and local checkpoint must agree on the paused owner and reservations. The updater verifies all managed bytes against the original Git tree, index and tracked composer before staging. A changed input, active process or different registration blocks the transition.

Rollback restores the exact former inactive receipt for the paused worktree. The inherited receipt grants no authority to resume. Normal updates and standalone relocation keep the usual ownership checks.

## Verify installed providers

Run `node .skill-tree/bin/install.js --verify --target <path>` without provider or skill selectors to verify the operations recorded for each provider in the installed profile. A shared package is checked for every registered owner. Explicit selectors still require the requested resources. Verification leaves files unchanged. Use `--project` for direct verification of a raw Director profile.

## Inspect activity

Use `director-package-update.py update-activity <checkout> --input <empty-object.json>` with an empty JSON object. The read-only response separates active Core, Director and review participants from earlier pauses, completed work and holds. The checkpoint digest identifies the inspected records. The activity response grants no installation or publication permission.

- Ready tasks without claims can remain queued. A blocked run waiting for a mandatory answer keeps the unresolved task and reservations. Explicit Director pauses stay paused.
- Completed deliveries require consistent terminal evidence. A retained current task reference is harmless only with a completion reference, recorded finish and no live queue entry, progress or claim. Confirmed historical merges with old preparation records remain visible without repeating external effects.
- A reviewed pull request waiting for the owner can stay open. Active review, pending validation, unknown hooks, incomplete dispatch, exclusive resources, queue writers and contradictory evidence block activation.
- A checkpoint candidate still needs a handshake or exact independent evidence. Elapsed time, a stop string and an empty claim list grant no exception.

## Cooperative checkpoints

An update places an exclusive request at the canonical queue. New launches, plugin invocations and competing installations must wait. A running command can settle the current effect. Core, review and Director helpers acknowledge a named participant at a durable boundary outside queue and publication writers. A prepared validation or provider operation must receive the original result first.

The coordinator checks the participant, command, host, operation token and checkpoint contents. The coordinator freezes the queue only after every active participant reaches a safe boundary or finishes. A second read under the freeze rejects a racing writer, changed acknowledgement or lost participant. Waiting uses local files. A timeout reports outstanding participants and confers no authority to install.

Only the original request can release the pause. A worker waiting before a step reloads the installed runtime and verifies the input bytes. A worker waiting after a step returns the earlier result without repeating the effect. Earlier pauses remain in the original records. An exited worker requires inspection of the saved checkpoint.

## Receiving worktrees

An automatic request seals the canonical queue before resolving related installations. A registered live workspace or retained branch for an open review needs a verified owner, Git registration, locator and installed profile. The release plan includes each required worktree and covers all managed changes and rollback receipts. A changed registration, dirty managed file or independent queue blocks activation.

The report lists unrelated external checkouts, historical local or merged results and proven absent terminal copies separately. A verified historical task mirror can retain earlier completed delivery evidence. The canonical queue remains authoritative. An excluded copy keeps all local files, including any outdated execution bindings. Future execution still requires the normal admission checks. No update removes worktrees, clears claims or answers a question.
