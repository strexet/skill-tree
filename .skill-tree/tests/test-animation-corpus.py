"""Corpus isolation and localization controls."""
import json
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-timeline.py")))
corpus = base["load"]("2d-regression")
sources = base["sources"]


class Corpus(base["Project"]):
    def setUp(self):
        super().setUp()
        self.req = json.loads((Path(__file__).parent / "fixtures/animation/request.json").read_bytes())
        self.manifest = corpus.materialize(self.root, self.req, sources)

    def test_pairs_and_scoring(self):
        inputs = corpus.load_sequences(self.root, self.manifest, sources)
        labels = corpus.load_sequences(self.root, self.manifest, sources, labels=True)
        self.assertEqual(self.manifest, corpus.materialize(self.root, self.req, sources))
        self.assertEqual(set(inputs), set(labels))
        self.assertEqual(len(labels), 32)
        for key, row in labels.items():
            if row["class"] == "seam" and row["defect"]:
                self.assertEqual(row["interval"], [len(inputs[key]["frames"]) - 1] * 2)
        self.assertTrue(all("defect" not in row and "class" not in row for row in inputs.values()))
        results = corpus.score(labels, {k: [] for k in labels})
        self.assertTrue(all(row["correct"] == row["missed"] == 1 for row in results.values()))
        predictions = {k: [2, 3] if v["class"] != "turn" else None for k, v in labels.items()}
        result = corpus.score(labels, predictions)
        self.assertEqual(result["swap"]["misplaced"], 1)
        self.assertEqual(result["swap"]["false_alarm"], 1)
        self.assertEqual(result["turn"]["uncertain"], 2)

    def test_corruption(self):
        self.pin(self.manifest["labels"]["path"], b"{}")
        with self.assertRaises(ValueError):
            corpus.load_sequences(self.root, self.manifest, sources, labels=True)
        data = corpus.load_sequences(self.root, self.manifest, sources)
        self.pin(next(iter(data.values()))["frames"][0]["image"]["path"], b"changed")
        with self.assertRaises(ValueError):
            corpus.load_sequences(self.root, self.manifest, sources)


if __name__ == "__main__":
    unittest.main()
