"""Reopen failed visual attempts and check bounded recovery."""

from pathlib import Path
import runpy
import json
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name("test-2d-concepts.py")))


class RecoveryTests(helpers["ArtCase"]):
    def setUp(self):
        super().setUp()
        base = self.write("merchant.png", helpers["PNG"](8, 6))
        selection = {"asset": "merchant", "revision": "v1"}
        self.call("sources", selection | {"target_use": "card", "status": "accepted",
                                          "image": base["path"]}, 0, "register")
        approval = self.write("owner.json", selection | {"kind": "owner-approval", "target_use": "card",
            "image_sha256": base["sha256"], "scope": "whole-image"})
        prompt = "Fix the grip without losing the buckle."
        brief = self.write("brief.json", {"kind": "2d-art-brief", "ready": True, "draft_prompt": prompt,
            "references": [base | {"role": "base"}], "route": {"source_sha256": base["sha256"]}})
        spec = {"images": [{"role": "base", "file": base}], "brief": brief, "prompt": prompt}
        self.spec = spec
        attempts = []
        for n in (1, 2):
            item, = self.generate(f"repair-{n}", spec, [n])
            rejection = {"kind": "visual-rejection", "output": item, "brief": brief, "feature": "grip",
                         "method": "full frame", "reason": "Thumb intersects handle", "useful": ["buckle"]}
            attempts.append(self.write(f"reject-{n}.json", rejection))
        self.request = {"base": selection, "approval": approval, "brief": brief, "attempts": attempts,
                        "budget": {"attempts": 3, "stop_after": 2},
                        "alternative": {"method": "smaller mask", "minutes": 5, "effort": "isolate thumb"}}

    def test_bounded_recovery(self):
        result = self.call("recovery", self.request)
        self.assertEqual(result["next_base"]["revision"], "v1")
        self.assertEqual(result["comparison_limit"], 1)
        self.assertEqual(result["action"], "compare")
        self.assertEqual(result["rejections"][0]["useful"], ["buckle"])
        self.assertEqual(result, self.call("recovery", self.request))
        self.assertTrue(self.call("sources", self.request["base"], 0, "reopen")["reproducible"])
        self.request["budget"]["attempts"] = 2
        stopped = self.call("recovery", self.request)
        self.assertEqual(stopped["comparison_limit"], 0)
        self.assertIn("grip", stopped["question"])

    def test_reordered_attempts_cannot_hide_a_repeated_failure(self):
        first, second = self.request["attempts"]
        row = json.loads((self.root / first["path"]).read_text())
        third, = self.generate("repair-3", self.spec, [4])
        last = self.write("reject-3.json", row | {"output": third})
        chain = self.write("chain.json", row | {"feature": "chain"})
        ordered = self.request | {"attempts": [chain, second, last], "budget": {"attempts": 4, "stop_after": 2}}
        self.assertEqual(self.call("recovery", ordered)["action"], "compare")
        self.call("recovery", ordered | {"attempts": [second, chain, last]}, 2)

    def test_invalid_budget_evidence_and_method(self):
        self.call("recovery", self.request | {"budget": {"attempts": 5}}, 2)
        self.call("recovery", self.request | {"attempts": self.request["attempts"][:1] * 2}, 2)
        self.call("recovery", self.request | {"brief": self.request["approval"]}, 2)
        same = self.request["alternative"] | {"method": "Full Frame"}
        self.assertEqual(self.call("recovery", self.request | {"alternative": same})["action"], "ask-owner")
        self.write("reject-1.json", {})
        self.call("recovery", self.request, 2)



class OperationTests(helpers["ArtCase"]):
    def setUp(self):
        super().setUp()
        self.specs = [dict(provider=self.provider, prompt=prompt, images=[]) for prompt in ("restore", "alternative")]
        methods = [self.call("provider-run", dict(action="preflight", spec=s))["method"] for s in self.specs]
        self.grant = dict(kind="owner-generation-budget", operation="restore", owner="fixture", unit="credits",
                          lanes={"ear": methods}, attempts=3, parallel=1, stop_after=2, units=6, per_attempt=2)
        self.permission = self.write("permission", self.grant)

    def prepare(self, name, prior=None, method=0, status=0):
        scope = dict(authorization=self.permission, lane="ear", retry_of=prior)
        result = self.call("provider-run", dict(action="prepare", attempt=name, spec=self.specs[method], operation=scope), status)
        if not status:
            return dict(attempt=name, request_sha256=result["request_sha256"])

    def step(self, key, action, status=0, **extra):
        return self.call("provider-run", dict(key, action=action, **extra), status)

    def test_interruption_and_reconciliation(self):
        first = self.prepare("one")
        dispatch = self.step(first, "claim", reference="fixture")
        self.assertNotIn("operation", dispatch["dispatch"]["execution"])
        unresolved = self.call("provider-run", dict(action="reopen", attempt="one"))
        retry = self.prepare("two", "one")
        self.step(retry, "claim", 2, reference="fixture")
        self.step(first, "record", result=dict(status="interrupted", reference="timeout"))
        self.step(retry, "claim", 2, reference="fixture")
        proof = dict(kind="provider-reconciliation", dispatch=unresolved["evidence"]["dispatch"],
                     result=dict(status="failed", reference="checked with provider", duration_ms=10,
                                 usage=dict(tokens=25, spend=1, agent_ms=7, other=2)))
        self.step(first, "reconcile", 2, evidence=self.write("bad", dict(proof, dispatch=None)))
        result = self.step(first, "reconcile", evidence=self.write("settle", proof))
        self.assertIn("interruption", result["evidence"])
        report = self.step(first, "account")
        self.assertEqual(report["totals"], dict(tokens=25, spend=1))
        self.assertEqual(report["observed"]["unmatched"], {"other": 2})
        for name in ("local_ms", "provider_ms", "agent_ms", "attempt_ms"):
            self.assertIsNotNone(report["observed"][name])
        self.step(retry, "claim", reference="fixture")
        self.step(retry, "record", result=dict(status="failed", reference="failure"))
        self.assertEqual(self.step(retry, "account")["totals"], dict(tokens=None, spend=None))
        self.assertIn("Repeated", self.step(self.prepare("three", "two"), "claim", 2, reference="fixture")["error"])
        alternative = self.prepare("different", "two", method=1)
        self.step(alternative, "claim", reference="fixture")
        self.step(alternative, "record", result=dict(status="failed", reference="failed alternative"))
        self.assertIn("exhausted", self.step(self.prepare("over", "different", 1), "claim", 2, reference="fixture")["error"])

    def test_prior_charges_survive_settlement(self):
        first = self.prepare("one")
        self.step(first, "claim", reference="fixture")
        reply = self.step(first, "record", result=dict(status="interrupted", reference="provider",
                                                       usage=dict(spend=6, tokens=50)))
        proof = dict(kind="provider-reconciliation", dispatch=reply["evidence"]["dispatch"],
                     result=dict(status="failed", reference="confirmed failure"))
        bad = dict(proof, result=dict(proof["result"], usage=dict(spend=1)))
        self.step(first, "reconcile", 2, evidence=self.write("conflict", bad))
        self.step(first, "reconcile", evidence=self.write("known", proof))
        self.assertEqual(self.step(first, "account")["totals"], dict(spend=6, tokens=50))
        self.assertIn("exhausted", self.step(self.prepare("two", "one"), "claim", 2, reference="fixture")["error"])

    def test_incomplete_adapter_result_requires_reconciliation(self):
        import os
        import sys
        from unittest.mock import patch
        adapter = self.root / "fixture"
        result = dict(status="succeeded", reference="charged", outputs=["missing.png"], usage=dict(spend=5))
        adapter.write_text(f"#!{sys.executable}\nprint({json.dumps(result)!r})\n")
        adapter.chmod(0o700)
        operation = dict(authorization=self.permission, lane="ear", retry_of=None)
        with patch.dict(os.environ, {"SKILL_TREE_2D_PROVIDER_EXECUTABLE": str(adapter)}):
            row = self.call("provider-run", dict(action="execute", attempt="one", operation=operation, spec=self.specs[0]))
        self.assertEqual(row["status"], "interrupted")
        self.assertEqual(row["outcome"]["usage"], {"spend": 5})
        self.assertEqual(row["outcome"]["reference"], "charged")
        self.step(self.prepare("two", "one"), "claim", 2, reference="fixture")

    def test_cancellation_rejection_and_scope(self):
        cancelled = self.prepare("cancel")
        self.assertEqual(self.step(cancelled, "cancel", reason="withdrawn")["status"], "cancelled")
        self.step(cancelled, "claim", 2, reference="fixture")
        first = self.prepare("one")
        attempt = self.step(first, "claim", reference="fixture")
        output = attempt["output_directory"]+"/sample.png"
        self.write(output, helpers["PNG"](5, 6))
        self.step(first, "record", result=dict(status="succeeded", reference="ready", outputs=[output]))
        self.assertEqual(self.prepare("one"), first)
        self.prepare("one", method=1, status=2)
        self.step(self.prepare("copy"), "claim", 2, reference="fixture")
        self.assertEqual(self.step(first, "reject", reason="ear missing")["status"], "rejected")
        self.step(self.prepare("wrong"), "claim", 2, reference="fixture")
        self.specs[0]["timeout_seconds"] = 20
        self.prepare("changed", "one", status=2)
        self.step(self.prepare("other", "one", 1), "claim", reference="fixture")
        self.step(first, "cancel", 2, reason="late")

    def test_competing_attempts_reserve_once(self):
        import subprocess
        import sys
        rows = [self.prepare(name) for name in ("one", "two")]
        processes = []
        for i, key in enumerate(rows):
            request = self.write(str(i), dict(key, action="claim", reference="fixture"))
            processes.append(subprocess.Popen([sys.executable, str(helpers["SCRIPTS"] / "2d-workflow.py"),
                          str(self.root), "--provider-run", "--input", str(self.root / request["path"])],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        output = [p.communicate(timeout=30) for p in processes]
        self.assertEqual(sorted(p.returncode for p in processes), [0, 2], output)
        self.assertEqual(len(list(self.root.rglob("dispatch.json"))), 1)
        self.assertEqual(len(self.step(rows[0], "account")["reservations"]), 1)


if __name__ == "__main__":
    unittest.main()
