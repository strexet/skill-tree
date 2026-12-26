"""One character movement resolution, two host skeleton mappings."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest

two = runpy.run_path(str(Path(__file__).with_name("test-animation-intent-two.py")))
base = two["keys"]["base"]


class Character(base["Project"]):
    def setUp(self):
        super().setUp()
        self.targets = {host: {k: host + "-" + k for k in ("left-foot", "right-foot", "left-hand", "right-hand")}
                        for host in ("authored", "imported")}
        self.clip = dict(subject="fox", source=self.pin("source", b"animation"), targets=self.targets,
                         samples=[dict(phase="strike", time=0, contacts=["left-foot"], grip="right", prop="staff")])
        self.clip["brief"] = two["brief"](self, "hurt", "hurt", "limp-right")
        self.request = dict(schema=1, clips=dict(walk=self.clip))

    def cmd(self, error=None, **extra):
        self.pin("job.json", dict(self.request, **extra))
        r = subprocess.run([sys.executable, "-B", str(base["SCRIPTS"] / "3d-stages.py"), "--root", self.root,
                            "--run", "fox", "movement", "--input", "job.json"], text=True, capture_output=True)
        self.assertEqual(r.returncode, 2 if error else 0, r.stderr)
        if error:
            self.assertIn(error, r.stderr)
        else:
            return json.loads(r.stdout)

    def captures(self, plan, wrong="", grip=False, key="walk", gait="limp-right"):
        result = {}
        for host, rig in self.targets.items():
            sample = dict(phase="strike", time=0, contacts=[rig["left-foot"]], prop="staff",
                          anchor=rig["left-hand" if grip else "right-hand"],
                          observed=dict(gait="limp-left" if host == wrong else gait, grip="right"))
            result[host] = self.pin(key + host + ".json", dict(schema=1, host=host, clip=key, samples=[sample],
                                                       revision=plan["revisions"][key]))
        return {key: result}

    def test_playback(self):
        plan = self.cmd()
        self.assertEqual(self.cmd(captures=self.captures(plan))["status"], "checked")
        for host in self.targets:
            self.cmd("movement", captures=self.captures(plan, host))
        self.cmd("anchor", captures=self.captures(plan, grip=True))
        self.targets["imported"]["left-foot"] = self.targets["imported"]["right-foot"]
        self.cmd("mapping")

    def test_revision(self):
        self.request["clips"]["alternate"] = dict(self.clip, brief=two["brief"](self, "west", "fine", "normal", "west"))
        plan = self.cmd()
        self.clip["brief"] = two["brief"](self, "recovered", "well", "normal")
        current = self.cmd(previous=plan["revisions"])
        self.assertEqual(current["reopen"], ["walk"])
        self.assertEqual(current["expectations"]["walk"]["gait"], "normal")
        self.cmd("revision", clips={"walk": self.clip}, captures=self.captures(plan))
        captures = self.captures(current, gait="normal")
        captures.update(self.captures(current, key="alternate", gait="normal"))
        self.assertEqual(self.cmd(captures=captures)["status"], "checked")
        del self.clip["brief"]
        self.assertEqual(self.cmd()["expectations"]["walk"], {})
        self.targets["authored"].pop("left-foot")
        self.cmd("mapping")


if __name__ == "__main__":
    unittest.main()
