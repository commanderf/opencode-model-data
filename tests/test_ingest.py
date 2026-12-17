#!/usr/bin/env python3
"""Offline-Tests für ingest.py: python3 -m unittest discover -s tests"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ingest  # noqa: E402

DOCS_HTML = """
<h2 id="privacy">Privacy</h2>
<ul>
<li>Big Pickle: During its free period, collected data may be used to improve the model.</li>
<li>Safe Model: Not used for model training. Data is retained for 30 days.</li>
</ul>
<h3 id="free-models">Free models</h3>
<ul>
<li>Big Pickle is a stealth model that's free on OpenCode for a limited time. The team is using this time to collect feedback and improve the model.</li>
<li>Jev 1.13 Free is free on OpenCode for a limited time. Its provider follows a zero-retention policy and does not use your data for model training.</li>
<li>Safe Model is free on OpenCode for a limited time. It's not available in the EU.</li>
</ul>
<h2 id="next">Next</h2>
"""


def model(id_, name, input_price=0, output_price=0, status=None):
    item = {
        "id": id_,
        "name": name,
        "family": id_,
        "modalities": {"input": ["text", "image"], "output": ["text"]},
        "limit": {"context": 200000, "output": 32000},
        "tool_call": True,
        "reasoning": True,
        "attachment": True,
        "structured_output": False,
        "temperature": True,
        "release_date": "2026-01-01",
        "cost": {"input": input_price, "output": output_price, "cache_read": 0.1},
    }
    if status:
        item["status"] = status
    return item


def modelsdev_payload():
    return {
        "opencode": {
            "models": {
                "big-pickle": model("big-pickle", "Big Pickle", status="deprecated"),
                "paid-model": model("paid-model", "Paid Model", 3, 15),
                "mystery-free": model("mystery-free", "Mystery Free", 0, 0),
            }
        },
        "opencode-go": {
            "models": {
                "glm-5.3": model("glm-5.3", "GLM-5.3", 0.3, 1.2),
                "beam-free": model("beam-free", "Beam Free", 0, 0),
            }
        },
    }


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.docs_free = ingest.parse_free_entries(DOCS_HTML)
        self.privacy = ingest.parse_privacy_exceptions(DOCS_HTML)
        self.now = "2026-12-17T13:30:00Z"
        self.live = {
            "opencode": {"big-pickle", "paid-model", "mystery-free"},
            "opencode-go": {"glm-5.3", "beam-free"},
        }

    def test_docs_parsing(self):
        self.assertEqual(set(self.docs_free), {"bigpickle", "jev113free", "safemodel"})
        pickle = self.docs_free["bigpickle"]
        self.assertTrue(pickle["limited_time"])
        self.assertIn("limited-time", pickle["flags"])
        self.assertIn("stealth", pickle["flags"])
        self.assertIn("feedback-program", pickle["flags"])
        self.assertIn("trains-on-data", pickle["flags"])
        jev = self.docs_free["jev113free"]
        self.assertIn("zero-retention", jev["flags"])
        self.assertEqual(jev["training"], "none")
        safe = self.docs_free["safemodel"]
        self.assertIn("region-restricted", safe["flags"])
        self.assertEqual(self.privacy["safemodel"]["retentionDays"], 30)
        self.assertEqual(self.privacy["bigpickle"]["training"], "may-train")

    def test_snapshot_and_free_classification(self):
        snapshot = ingest.build_snapshot(
            modelsdev_payload(), self.live, self.docs_free, self.privacy, None, self.now
        )
        ingest.validate_snapshot(snapshot)
        by_key = {item["key"]: item for item in snapshot["models"]}

        pickle = by_key["opencode/big-pickle"]
        self.assertEqual(pickle["free"]["kind"], "limited-time")
        self.assertEqual(pickle["free"]["status"], "confirmed")
        self.assertEqual(pickle["availability"], "live")  # live schlägt deprecated
        self.assertEqual(len(pickle["conflicts"]), 1)
        self.assertEqual(pickle["privacy"]["training"], "may-train")

        paid = by_key["opencode/paid-model"]
        self.assertEqual(paid["free"]["kind"], "paid")
        self.assertNotIn("status", paid["free"])
        self.assertEqual(paid["pricing"]["input"], 3)
        self.assertEqual(paid["privacy"], {"training": "unknown"})

        mystery = by_key["opencode/mystery-free"]
        self.assertEqual(mystery["free"]["kind"], "open-free")
        self.assertEqual(mystery["free"]["status"], "uncertain")
        self.assertIn("Not in the official docs", mystery["free"]["note"])

        glm = by_key["opencode-go/glm-5.3"]
        self.assertEqual(glm["free"]["kind"], "subscription-included")
        self.assertEqual(glm["free"]["flags"], ["usage-limited"])
        self.assertEqual(glm["free"]["status"], "uncertain")

        beam = by_key["opencode-go/beam-free"]
        self.assertEqual(beam["free"]["kind"], "open-free")
        self.assertEqual(beam["free"]["status"], "uncertain")

        # since bleibt beim zweiten Lauf erhalten
        snapshot2 = ingest.build_snapshot(
            modelsdev_payload(), self.live, self.docs_free, self.privacy, snapshot,
            "2026-12-18T13:30:00Z",
        )
        by_key2 = {item["key"]: item for item in snapshot2["models"]}
        self.assertEqual(by_key2["opencode/paid-model"]["firstSeen"], self.now)
        self.assertEqual(by_key2["opencode/big-pickle"]["firstSeen"], self.now)
        self.assertEqual(by_key2["opencode/big-pickle"]["free"]["since"], "2026-12-17")

    def test_events_and_dedupe(self):
        previous = ingest.build_snapshot(
            modelsdev_payload(), self.live, self.docs_free, self.privacy, None, self.now
        )
        # paid-model wird teurer und deprecated, mystery-free kostet plötzlich, neu: fresh
        changed = modelsdev_payload()
        changed["opencode"]["models"]["paid-model"] = model(
            "paid-model", "Paid Model", 4, 15, status="deprecated"
        )
        changed["opencode"]["models"]["mystery-free"] = model(
            "mystery-free", "Mystery Free", 1, 2
        )
        changed["opencode"]["models"]["fresh"] = model("fresh", "Fresh Model", 1, 2)
        live2 = {
            "opencode": {"big-pickle"},
            "opencode-go": {"glm-5.3", "beam-free"},
        }
        snapshot2 = ingest.build_snapshot(
            changed, live2, self.docs_free, self.privacy, previous,
            "2026-12-18T13:30:00Z",
        )
        events = ingest.build_events(previous, snapshot2, set(), "2026-12-18T13:30:00Z")
        types = {(event["modelKey"], event["type"]) for event in events}
        self.assertIn(("opencode/paid-model", "deprecated"), types)
        self.assertIn(("opencode/paid-model", "price_changed"), types)
        self.assertIn(("opencode/fresh", "model_added"), types)
        self.assertIn(("opencode/mystery-free", "free_ended"), types)
        # zweiter Lauf mit denselben Daten erzeugt keine doppelten Events
        ids = {event["id"] for event in events}
        again = ingest.build_events(previous, snapshot2, ids, "2026-12-18T13:30:00Z")
        self.assertEqual(again, [])
        # Auch ein bereits deprecated Free-Modell erzeugt nicht täglich free_ended
        previous_dep = modelsdev_payload()
        previous_dep["opencode"]["models"]["old-free"] = model(
            "old-free", "Old Free", 0, 0, status="deprecated"
        )
        live_dep = {
            "opencode": {"big-pickle", "paid-model", "mystery-free"},
            "opencode-go": {"glm-5.3", "beam-free"},
        }
        snap_a = ingest.build_snapshot(
            previous_dep, live_dep, self.docs_free, self.privacy, None, self.now
        )
        snap_b = ingest.build_snapshot(
            previous_dep, live_dep, self.docs_free, self.privacy, snap_a,
            "2026-12-18T13:30:00Z",
        )
        self.assertEqual(
            ingest.build_events(snap_a, snap_b, set(), "2026-12-18T13:30:00Z"), []
        )

    def test_validation_rejects_bad_data(self):
        snapshot = ingest.build_snapshot(
            modelsdev_payload(), self.live, self.docs_free, self.privacy, None, self.now
        )
        snapshot["models"][0]["pricing"]["input"] = -1
        with self.assertRaises(ValueError):
            ingest.validate_snapshot(snapshot)

    def test_go_doc_names(self):
        html = (
            "<table><thead><tr><th>Model</th><th>Input</th></tr></thead>"
            "<tbody><tr><td>GLM-5.4</td><td>$1</td></tr></tbody></table>"
        )
        self.assertEqual(ingest.parse_go_doc_names(html), {"glm54"})


if __name__ == "__main__":
    unittest.main()
