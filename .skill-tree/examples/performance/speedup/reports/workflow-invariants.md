# Workflow invariant catalogue

The catalogue anchors the research models to the admitted `8c2e0c5f3` production source. Run `python3 -B .skill-tree/examples/performance/speedup/invariant-model.py` and `python3 -B .skill-tree/examples/performance/speedup/test-invariant-model.py`. The model result stream SHA-256 is `5c623a131b8669d49c88b5acf60661ce74c0f0c8759b12243c9bb54b71564c04`.

## Bounds and assumptions

Claim, check and commit histories are exhausted by breadth-first search over finite states. The histories use two claim owners, two candidate revisions and one prepared attempt for the selected check or commit. Gate models exhaust Boolean inputs and all nonempty two-path masks where effective path coverage matters. Allowed and denied transition counts check reachability and rule sensitivity. Relative source names refer to `.skill-tree/common/scripts/`. The source-to-model projection assumes an owned queue writer, recorded source identities and authentic provider and actor observations.

| Invariant | Source guard | Modeled transition and assumptions | Evaluated / allowed / denied |
| --- | --- | --- | ---: |
| `exclusive-claim` | `run-workspaces.py` claim reservation and `workflow-state.py::assert_scope` | Two owners, one task, claim and release. A repeated claim by the current owner is idempotent. | 12 / 6 / 6 |
| `completed-dependencies` | `workflow-state.py::begin_task` and `require_completed_dependencies` | Ready task admission needs a current claim plus completed and source-qualified predecessors. | 16 / 1 / 15 |
| `fresh-check` | `workflow-state.py::prepare_check`, `record_check_result`, `validate_task_checks` and `check_snapshot` | Two source revisions, one prepared attempt and latest accepted result. Reconciliation clears the original stale attempt before a new launch. | 70 / 18 / 52 |
| `one-scoped-commit` | `workflow-state.py::complete_task_commit` and `complete` | A Core-owned prepared scoped commit can be attributed once and replayed from the exact receipt. The external-commit lane relies on the coordinator for the scoped Git commit. | 16 / 5 / 11 |
| `role-independence` | `decision-governance.py::_prepare` and `_record` | Actual actor identity and context must both be independent of current role participants. Role provenance and authority stay current. | 16 / 1 / 15 |
| `significant-decision` | `decision-governance.py` acceptance and `decision-orchestration.py::next_value` | A significant question requires a current critic. A disputed decision needs a current arbiter. The projection retains a current independent resolver. | 64 / 9 / 55 |
| `exact-full-review` | `pr-review-state.py::reviewed`, `generated_review_projection` and provider inventory guards | Head, base and target match. Two-path inventory and context must be complete, including changes handled through generated coverage. | 384 / 3 / 381 |
| `finding-retention` | `decision-orchestration.py::mutate` review and resolution transitions; `fresh_resolutions` | The same-source review retains required findings. Valid rejection, deferral and re-review use the applicable recorded resolution and checks. | 16 / 1 / 15 |
| `final-check-coverage` | `pr-review-state.py::full_cycle_coverage` | The two-path reviewed file set is covered by effective current final checks on the reviewed candidate. | 96 / 5 / 91 |
| `provider-preflight` | `pr-review-state.py` provider handoff, current review and merge preparation | Reads bind head, base and target alongside explicit authority, required checks, applicable approval and discussion resolution. | 64 / 1 / 63 |
| `provider-update-predicate` | `pr-review-state.py::GitHubProvider.merge` and `_merge_expected_head` | The ordinary provider update predicates the head after a separate preflight read. An operation requiring atomic target-base comparison is denied when the provider lacks the capability. | 16 / 3 / 13 |
| `owned-cleanup` | `run-workspaces.py::cleanup_worktree_owner` and the cleanup workflow in `workflow-state.py` | Cleanup needs the registered worktree, matching ownership and delivery, a clean scoped checkout and cleared resource ownership. The model omits filesystem recovery transitions. | 32 / 1 / 31 |
| `director-isolation` | `parallel-preview.py` conflict and dependency previews; `director-run.py` supervised admission | Pairwise write intersections, shared validation inputs and exclusive reservations are guarded. Hidden effects outside declared scopes fall outside the bounded projection. | 16 / 1 / 15 |
| `director-generation` | `director-run.py` supervised generation and source result bindings | Only the current generation, matching actor and exact assignment, launch and source receipt may submit work. | 32 / 1 / 31 |

## Counterexample controls

Every source projection satisfies the stated model invariant in the explored domain. Each injected guard removal yields a finite counterexample. The 17 controls demonstrate sensitivity to the named failure mode. The catalogue has no verified current defect from the explored transitions. Provider atomicity is a capability boundary documented in the source.

```json
{
  "exclusive-claim": {
    "primary": [
      {
        "transition": "claim:1",
        "before": 0,
        "after": 1
      },
      {
        "transition": "claim:2",
        "before": 1,
        "after": 3
      }
    ],
    "additional": []
  },
  "completed-dependencies": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "selected_ready": true,
          "claim_matches": true,
          "dependency_complete": true,
          "dependency_current": false
        },
        "violated": [
          "dependency_current"
        ]
      }
    ],
    "additional": []
  },
  "fresh-check": {
    "primary": [
      {
        "transition": "prepare",
        "before": [
          0,
          null,
          null,
          false
        ],
        "after": [
          0,
          0,
          null,
          false
        ]
      },
      {
        "transition": "record",
        "before": [
          0,
          0,
          null,
          false
        ],
        "after": [
          0,
          null,
          0,
          false
        ]
      },
      {
        "transition": "edit",
        "before": [
          0,
          null,
          0,
          false
        ],
        "after": [
          1,
          null,
          0,
          false
        ]
      },
      {
        "transition": "complete",
        "before": [
          1,
          null,
          0,
          false
        ],
        "after": [
          1,
          null,
          0,
          true
        ]
      }
    ],
    "additional": []
  },
  "one-scoped-commit": {
    "primary": [
      {
        "transition": "prepare",
        "before": [
          false,
          0,
          false
        ],
        "after": [
          true,
          0,
          false
        ]
      },
      {
        "transition": "commit",
        "before": [
          true,
          0,
          false
        ],
        "after": [
          true,
          1,
          false
        ]
      },
      {
        "transition": "commit",
        "before": [
          true,
          1,
          false
        ],
        "after": [
          true,
          2,
          false
        ]
      }
    ],
    "additional": []
  },
  "role-independence": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "authority_current": true,
          "actor_independent": true,
          "context_independent": false,
          "input_current": true
        },
        "violated": [
          "context_independent"
        ]
      }
    ],
    "additional": []
  },
  "significant-decision": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "authority_current": true,
          "resolver_current": true,
          "significant": true,
          "critic_current": false,
          "disagreement": false,
          "arbiter_current": false
        },
        "violated": [
          "critic_when_significant"
        ]
      }
    ],
    "additional": []
  },
  "exact-full-review": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "head_exact": true,
          "base_exact": true,
          "target_exact": true,
          "provider_inventory_complete": false,
          "context_current": true,
          "changed_paths": 1,
          "reviewed_paths": 1
        },
        "violated": [
          "provider_inventory_complete"
        ]
      }
    ],
    "additional": [
      {
        "guard": "head_exact",
        "trace": [
          {
            "transition": "accept",
            "inputs": {
              "head_exact": false,
              "base_exact": true,
              "target_exact": true,
              "provider_inventory_complete": true,
              "context_current": true,
              "changed_paths": 1,
              "reviewed_paths": 1
            },
            "violated": [
              "head_exact"
            ]
          }
        ]
      },
      {
        "guard": "base_exact",
        "trace": [
          {
            "transition": "accept",
            "inputs": {
              "head_exact": true,
              "base_exact": false,
              "target_exact": true,
              "provider_inventory_complete": true,
              "context_current": true,
              "changed_paths": 1,
              "reviewed_paths": 1
            },
            "violated": [
              "base_exact"
            ]
          }
        ]
      },
      {
        "guard": "review_paths_exact",
        "trace": [
          {
            "transition": "accept",
            "inputs": {
              "head_exact": true,
              "base_exact": true,
              "target_exact": true,
              "provider_inventory_complete": true,
              "context_current": true,
              "changed_paths": 1,
              "reviewed_paths": 0
            },
            "violated": [
              "review_paths_exact"
            ]
          }
        ]
      }
    ]
  },
  "finding-retention": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "current_review": true,
          "required_findings_preserved": false,
          "resolution_current": true,
          "checks_current": true
        },
        "violated": [
          "required_findings_preserved"
        ]
      }
    ],
    "additional": []
  },
  "final-check-coverage": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "review_current": true,
          "required_checks_passed": true,
          "check_inputs_current": true,
          "reviewed_paths": 1,
          "covered_paths": 0
        },
        "violated": [
          "all_reviewed_paths_covered"
        ]
      }
    ],
    "additional": []
  },
  "provider-preflight": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "owner_merge_grant": true,
          "reviewed_head_current": true,
          "reviewed_base_current": false,
          "provider_checks_passed": true,
          "approvals_satisfied": true,
          "required_threads_resolved": true
        },
        "violated": [
          "reviewed_base_current"
        ]
      }
    ],
    "additional": []
  },
  "provider-update-predicate": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "head_update_predicate": true,
          "preflight_bound": true,
          "requires_atomic_base": true,
          "provider_atomic_base": false
        },
        "violated": [
          "supported_predicate"
        ]
      }
    ],
    "additional": []
  },
  "owned-cleanup": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "exact_worktree": true,
          "ownership_verified": false,
          "delivery_complete": true,
          "clean_scoped_checkout": true,
          "no_active_resources": true
        },
        "violated": [
          "ownership_verified"
        ]
      }
    ],
    "additional": []
  },
  "director-isolation": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "writes_disjoint": true,
          "writes_vs_check_inputs_disjoint": false,
          "resources_disjoint": true,
          "dependency_satisfied": true
        },
        "violated": [
          "writes_vs_check_inputs_disjoint"
        ]
      }
    ],
    "additional": []
  },
  "director-generation": {
    "primary": [
      {
        "transition": "accept",
        "inputs": {
          "current_generation": false,
          "actor_matches": true,
          "assignment_matches": true,
          "launch_matches": true,
          "source_matches": true
        },
        "violated": [
          "current_generation"
        ]
      }
    ],
    "additional": []
  }
}
```
