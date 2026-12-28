"""Offline demo boundaries and pricing checks."""
import itertools
import tempfile
import unittest
from unittest.mock import patch

from app.domain import Problem, best_price, load_catalog
from app.server import seed_orders
from app.service import Service


class DemoTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service = Service(load_catalog(), directory.name)

    def test_non_demo_domain_is_rejected_before_delivery(self):
        with patch.object(self.service.mailer, "send") as send:
            with self.assertRaises(Problem):
                self.service.request_link("guest@example.org", "local", "http://localhost")
            send.assert_not_called()

    def test_simulated_link_works_once_without_network(self):
        with patch("socket.socket", side_effect=AssertionError("Unexpected network access")):
            reply = self.service.request_link("guest@example.test", "local", "http://localhost")
            self.assertTrue(reply["demoLink"].startswith("#verify="))
            token = reply["demoLink"].removeprefix("#verify=")
            session = self.service.verify(token, "local")
            self.assertEqual(self.service.session(session, "customer")["principal"], "guest@example.test")
            with self.assertRaises(Problem):
                self.service.verify(token, "local")

    def test_startup_has_only_fictional_reservations(self):
        seed_orders(self.service)
        report = self.service.dashboard({"role": "founder"})
        self.assertEqual(len(report["orders"]), 3)
        self.assertEqual(report["collectedCents"], 0)
        for order in report["orders"]:
            self.assertTrue(order["email"].endswith("@example.test"))
            self.assertEqual(order["channel"], "demo")

    def test_bundle_cost_matches_exhaustive_search(self):
        prices = range(50, 351, 50)
        for count, pair, triple in itertools.product(range(1, 16), prices, prices):
            rule = {"unitCents": 100, "bundles": [
                {"quantity": 2, "cents": pair}, {"quantity": 3, "cents": triple}
            ]}
            expected = min(
                p * pair + t * triple + 100 * (count - 2 * p - 3 * t)
                for t in range(count // 3 + 1)
                for p in range((count - 3 * t) // 2 + 1)
            )
            self.assertEqual(best_price(count, rule)["cents"], expected, (count, pair, triple))
