#!/usr/bin/env python3
"""Behavior tests for the CDJ monitor. No network."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

import monitor


def listing(sku, **overrides):
    item = {
        "id": sku,
        "title": "Used Pioneer DJ CDJ-3000 DJ Player",
        "model": "CDJ-3000",
        "price": 1899.99,
        "condition": "Great",
        "store": "Austin, TX",
        "url": f"https://www.guitarcenter.com/{sku}",
    }
    item.update(overrides)
    return item


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.seen_path = root / "seen.json"
        self.failure_path = root / "fetch_state.json"
        self.seen_patch = patch.object(monitor, "STATE_PATH", self.seen_path)
        self.failure_patch = patch.object(monitor, "FAILURE_PATH", self.failure_path)
        self.seen_patch.start()
        self.failure_patch.start()
        self.seen_path.write_text(
            json.dumps({"site-known": {"title": "Used Pioneer DJ CDJ-3000 DJ Player", "first_seen": "2026-12-01T00:00:00"}}, indent=1)
            + "\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.failure_patch.stop()
        self.seen_patch.stop()
        self.tmp.cleanup()

    def test_missing_topic_exits_nonzero_and_does_not_fetch(self):
        env = {key: value for key, value in os.environ.items() if key != "NTFY_TOPIC"}
        with patch.dict(os.environ, env, clear=True):
            with patch.object(monitor, "fetch") as fetch:
                code = monitor.main()
        self.assertEqual(code, 1)
        fetch.assert_not_called()

    def test_blank_topic_exits_nonzero(self):
        with patch.dict(os.environ, {"NTFY_TOPIC": "   "}):
            with patch.object(monitor, "fetch") as fetch:
                self.assertEqual(monitor.main(), 1)
        fetch.assert_not_called()

    def test_missing_seen_file_does_not_alert(self):
        self.seen_path.unlink()
        with patch.dict(os.environ, {"NTFY_TOPIC": "tema"}):
            with patch.object(monitor, "fetch") as fetch:
                with patch.object(monitor, "publish") as publish:
                    code = monitor.main()
        self.assertEqual(code, 1)
        fetch.assert_not_called()
        publish.assert_not_called()

    def test_known_ids_do_not_alert_or_rewrite_state(self):
        current = {"site-known": listing("site-known")}
        before = self.seen_path.read_bytes()
        with patch.dict(os.environ, {"NTFY_TOPIC": "tema"}):
            with patch.object(monitor, "fetch", return_value=current):
                with patch.object(monitor, "publish") as publish:
                    code = monitor.main()
        self.assertEqual(code, 0)
        publish.assert_not_called()
        self.assertEqual(self.seen_path.read_bytes(), before)
        self.assertFalse(self.failure_path.exists())

    def test_seeded_repository_ids_are_not_alerted(self):
        repo_seen = Path(__file__).resolve().parent / "seen.json"
        self.seen_path.write_bytes(repo_seen.read_bytes())
        before = self.seen_path.read_bytes()
        seeded = json.loads(before.decode("utf-8"))
        current = {sku: listing(sku, title=meta["title"]) for sku, meta in seeded.items()}
        with patch.dict(os.environ, {"NTFY_TOPIC": "tema"}):
            with patch.object(monitor, "fetch", return_value=current):
                with patch.object(monitor, "publish") as publish:
                    code = monitor.main()
        self.assertEqual(code, 0)
        publish.assert_not_called()
        self.assertEqual(self.seen_path.read_bytes(), before)
        self.assertGreaterEqual(len(seeded), 1)

    def test_new_listing_alerts_once_with_the_existing_format(self):
        current = {
            "site-known": listing("site-known"),
            "site-new": listing(
                "site-new",
                title="Used AlphaTheta CDJ-3000X DJ Player",
                model="CDJ-3000X",
                price=2099.5,
                condition="Fair",
                store="Denver, CO",
                url="https://www.guitarcenter.com/used-cdj",
            ),
        }
        with patch.dict(os.environ, {"NTFY_TOPIC": "tema-secreto"}):
            with patch.object(monitor, "fetch", return_value=current):
                with patch.object(monitor, "publish", wraps=monitor.publish) as publish:
                    with patch("monitor.requests.post") as post:
                        response = post.return_value
                        response.raise_for_status.return_value = None
                        code = monitor.main()
                        second = monitor.main()
        self.assertEqual(code, 0)
        self.assertEqual(second, 0)
        self.assertEqual(publish.call_count, 1)
        self.assertEqual(post.call_count, 1)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["topic"], "tema-secreto")
        self.assertEqual(payload["priority"], 5)
        self.assertEqual(payload["tags"], ["loud_sound"])
        self.assertEqual(
            payload["title"],
            "[CDJ-3000 monitor] 1 listado(s) NUEVO(S) usado(s) en Guitar Center",
        )
        self.assertIn("Used AlphaTheta CDJ-3000X DJ Player", payload["message"])
        self.assertIn("$2,099.50", payload["message"])
        self.assertIn("Fair", payload["message"])
        self.assertIn("Denver, CO", payload["message"])
        self.assertIn("https://www.guitarcenter.com/used-cdj", payload["message"])
        self.assertNotIn("site-known", payload["message"])
        self.assertNotIn("[CDJ-3000] Used Pioneer", payload["message"])
        saved = json.loads(self.seen_path.read_text(encoding="utf-8"))
        self.assertIn("site-new", saved)
        self.assertIn("site-known", saved)

    def test_failed_alert_does_not_mark_the_listing_seen(self):
        current = {"site-known": listing("site-known"), "site-new": listing("site-new", title="Used Pioneer DJ CDJ-3000 nuevo")}
        with patch.dict(os.environ, {"NTFY_TOPIC": "tema"}):
            with patch.object(monitor, "fetch", return_value=current):
                with patch("monitor.requests.post", side_effect=requests.ConnectionError("down")):
                    code = monitor.main()
        self.assertEqual(code, 1)
        saved = json.loads(self.seen_path.read_text(encoding="utf-8"))
        self.assertNotIn("site-new", saved)

    def test_fetch_failures_warn_once(self):
        with patch.dict(os.environ, {"NTFY_TOPIC": "tema"}):
            with patch.object(monitor, "fetch", side_effect=RuntimeError("algolia down")):
                with patch("monitor.time.sleep"):
                    with patch.object(monitor, "publish", return_value=True) as publish:
                        codes = [monitor.main() for _ in range(4)]
        self.assertEqual(codes, [1, 1, 1, 1])
        self.assertEqual(publish.call_count, 1)
        subject, body = publish.call_args.args[1], publish.call_args.args[2]
        self.assertIn("no responde", subject)
        self.assertIn("algolia down", body)
        self.assertEqual(publish.call_args.kwargs["priority"], 4)
        state = json.loads(self.failure_path.read_text(encoding="utf-8"))
        self.assertEqual(state["consecutive_failures"], 3)
        self.assertTrue(state["warned"])

    def test_success_resets_the_failure_warning(self):
        self.failure_path.write_text(
            json.dumps({"consecutive_failures": 3, "warned": True}) + "\n",
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"NTFY_TOPIC": "tema"}):
            with patch.object(monitor, "fetch", return_value={"site-known": listing("site-known")}):
                self.assertEqual(monitor.main(), 0)
            with patch.object(monitor, "fetch", side_effect=RuntimeError("otra vez")):
                with patch("monitor.time.sleep"):
                    with patch.object(monitor, "publish") as publish:
                        self.assertEqual(monitor.main(), 1)
        publish.assert_not_called()
        state = json.loads(self.failure_path.read_text(encoding="utf-8"))
        self.assertEqual(state["consecutive_failures"], 1)
        self.assertFalse(state["warned"])

    def test_listing_filter(self):
        used = {
            "displayName": "Used Pioneer DJ CDJ-3000 DJ Player",
            "price": 1899.99,
            "condition": {"lvl0": "Used", "lvl1": "Used > Great"},
            "storeName": "Austin, TX",
            "seoUrl": "/pioneer-cdj",
            "skuId": "site1",
        }
        got = monitor.listing_from_hit(used)
        self.assertEqual(got["model"], "CDJ-3000")
        self.assertEqual(got["condition"], "Great")
        self.assertEqual(got["url"], "https://www.guitarcenter.com/pioneer-cdj")

        x_model = dict(used, displayName="Used AlphaTheta CDJ-3000X DJ Player", skuId="site2")
        self.assertEqual(monitor.listing_from_hit(x_model)["model"], "CDJ-3000X")

        self.assertIsNone(monitor.listing_from_hit(dict(used, displayName="Used Pioneer DJ CDJ-3000 Decksaver", skuId="acc")))
        self.assertIsNone(monitor.listing_from_hit(dict(used, condition={"lvl0": "New", "lvl1": "New"}, skuId="new")))
        self.assertIsNone(monitor.listing_from_hit(dict(used, displayName="Used Numark CDJ-3000 DJ Player", skuId="other")))


if __name__ == "__main__":
    unittest.main()
