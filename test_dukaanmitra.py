import json
import os
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import parser
import server
import store


class BrowserSession:
    def __init__(self, address):
        self.address = address
        self.cookie = ""

    def request(self, path, data=None, origin=None, expected=200):
        connection = HTTPConnection(*self.address, timeout=5)
        headers = {"Cookie": self.cookie}
        if data is not None:
            headers["Content-Type"] = "application/json"
            if origin:
                headers["Origin"] = origin
        try:
            connection.request("GET" if data is None else "POST", "/api/" + path,
                               body=None if data is None else json.dumps(data), headers=headers)
            response = connection.getresponse()
            if cookie := response.getheader("Set-Cookie"):
                self.cookie = cookie.split(";", 1)[0]
            payload = json.loads(response.read())
            if response.status != expected:
                raise AssertionError(f"{path}: expected HTTP {expected}, got {response.status}: {payload}")
            return payload
        finally:
            connection.close()

    def propose(self, command, language="en"):
        return self.request("interpret", {"text": command, "language": language})

    def confirm(self, pending, expected=200):
        return self.request("transactions", {"confirmation_id": pending["confirmation_id"]},
                            expected=expected)


def rice_stock(state):
    return next(item["stock"] for item in state["products"] if item["name"].lower() == "rice")


class ShopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.local_env = patch.dict(os.environ, {"GEMINI_API_KEY": ""})
        cls.local_env.start()
        cls.addClassCleanup(cls.local_env.stop)
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        db = Path(cls.directory.name) / "shop.sqlite3"
        store.initialize(db)
        cls.app = server.AppServer(("127.0.0.1", 0), db, False, None)
        cls.addClassCleanup(cls.app.server_close)
        cls.thread = Thread(target=cls.app.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.app.shutdown)

    def setUp(self):
        self.browser = BrowserSession(self.app.server_address)

    def test_confirm_edit_and_undo_sale(self):
        baseline = self.browser.request("demo", {})
        pending = self.browser.propose("आज ५ किलो चावल ३०० रुपये में बेचा।", "hi")
        self.assertEqual(pending["proposal"]["kind"], "sale")
        self.assertEqual(self.browser.request("state")["metrics"], baseline["metrics"])
        self.assertEqual(rice_stock(self.browser.request("state")), rice_stock(baseline))

        after = self.browser.confirm(pending)
        record = after["transactions"][0]
        self.assertEqual(after["metrics"]["sales"], baseline["metrics"]["sales"] + 300)
        self.assertEqual(rice_stock(after), rice_stock(baseline) - 5)
        self.browser.confirm(pending, expected=409)
        self.browser.request(f"transactions/{record['id']}/edit", {"amount": 360}, expected=400)

        changed = self.browser.request(f"transactions/{record['id']}/edit",
                                       {"confirm": True, "amount": 360, "quantity": 6})
        self.assertEqual(changed["metrics"]["sales"], baseline["metrics"]["sales"] + 360)
        self.assertEqual(rice_stock(changed), rice_stock(baseline) - 6)
        reverted = self.browser.request(f"transactions/{record['id']}/undo", {"confirm": True})
        self.assertEqual(reverted["metrics"], baseline["metrics"])
        self.assertEqual(rice_stock(reverted), rice_stock(baseline))

    def test_credit_matches_demo_customer_across_languages(self):
        baseline = self.browser.request("demo", {})
        credit = self.browser.propose("रमेश को 500 रुपये का उधार दिया।", "hi")
        after = self.browser.confirm(credit)
        self.assertEqual(after["metrics"]["credit"], baseline["metrics"]["credit"] + 500)
        repayment = self.browser.propose("Ramesh ne 200 rupaye wapas diye.", "hinglish")
        after = self.browser.confirm(repayment)
        self.assertEqual(after["metrics"]["credit"], baseline["metrics"]["credit"] + 300)
        query = self.browser.propose("रमेश का कितना उधार है?", "hi")
        self.assertEqual((query["type"], query["query"]), ("query", "credit"))
        self.assertEqual(query["customer"], "Ramesh")
        self.assertEqual(query["state"]["metrics"]["credit"], baseline["metrics"]["credit"] + 300)

    def test_isolated_demo_confirmation_and_user_persistence(self):
        baseline = self.browser.request("demo", {})
        pending = self.browser.propose("I spent ₹150 on delivery.")
        second = BrowserSession(self.app.server_address)
        second.request("demo", {})
        second.confirm(pending, expected=409)
        self.assertEqual(second.request("state")["metrics"], baseline["metrics"])

        register = {"name": "Test Shop", "email": "shop@example.test", "password": "shop-pass-12345"}
        created = self.browser.request("register", register)
        self.assertFalse(created["user"]["demo"])
        self.assertEqual(created["transactions"], [])
        restock = self.browser.propose("Add 25 kg rice to stock at ₹42 per kg.")
        state = self.browser.confirm(restock)
        self.assertEqual(rice_stock(state), 25)
        self.assertEqual(state["products"][0]["cost_price"], 42)
        self.browser.request("logout", {})
        self.assertIsNone(self.browser.request("state")["user"])
        signed_in = self.browser.request("login", {"email": register["email"], "password": register["password"]})
        self.assertEqual(rice_stock(signed_in), 25)

    def test_rejects_cross_origin_and_negative_amount(self):
        self.browser.request("demo", {}, origin="https://another-shop.example", expected=403)
        baseline = self.browser.request("demo", {})
        self.browser.request("interpret", {"text": "Spent minus 150 rupees", "language": "en"}, expected=400)
        self.assertEqual(self.browser.request("state")["metrics"], baseline["metrics"])

    def test_cancel_and_demo_reset_discard_pending_confirmations(self):
        baseline = self.browser.request("demo", {})
        pending = self.browser.propose("I spent ₹150 on delivery.")
        self.browser.request("cancel", {"confirmation_id": pending["confirmation_id"]})
        self.browser.confirm(pending, expected=409)
        self.assertEqual(self.browser.request("state")["metrics"], baseline["metrics"])

        expense = self.browser.propose("I spent ₹150 on delivery.")
        after = self.browser.confirm(expense)
        self.assertEqual(after["metrics"]["expenses"], baseline["metrics"]["expenses"] + 150)
        self.assertEqual(after["metrics"]["profit"], baseline["metrics"]["profit"] - 150)
        stale = self.browser.propose("Sold 5 kg rice for ₹300.")
        self.browser.request("demo/reset", {}, expected=400)
        restored = self.browser.request("demo/reset", {"confirm": True})
        self.assertEqual(restored["metrics"], baseline["metrics"])
        self.assertEqual(rice_stock(restored), rice_stock(baseline))
        self.browser.confirm(stale, expected=409)


class InterpreterTests(unittest.TestCase):
    def test_decimal_amount_spoken_in_hindi(self):
        actual = parser.local_interpret("डिलीवरी पर डेढ़ सौ रुपये खर्च हुए।", [])
        self.assertEqual(actual["proposal"], {"kind": "expense", "amount": 150, "note": "डिलीवरी"})

    def test_declines_other_reporting_period_and_multiple_actions(self):
        for command in ("What were yesterday’s sales?", "Sold 5 kg rice for ₹300 then spent ₹30."):
            with self.subTest(command=command), self.assertRaises(ValueError):
                parser.local_interpret(command, [])


if __name__ == "__main__":
    unittest.main()
