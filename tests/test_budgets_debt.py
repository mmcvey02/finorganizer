"""Standing budgets (the same every month), and the Debt Payment category."""

import datetime as dt
import json
import os
import shutil
import tempfile
import unittest

from finorganizer import db, ledger as L
from finorganizer.server import App, respond


class StandingBudgetTests(unittest.TestCase):
    def test_monthly_budgets_from_older_versions_become_standing(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = os.path.join(d, "old.db")
        c = db.connect(path)
        groceries = L.find_category(c, "Groceries")["id"]
        dining = L.find_category(c, "Dining Out")["id"]
        travel = L.find_category(c, "Travel")["id"]
        fuel = L.find_category(c, "Fuel")["id"]
        now = dt.date.today()
        this_month = now.strftime("%Y-%m")
        last_year = "%d-%02d" % (now.year - 1, now.month)
        next_year = "%d-%02d" % (now.year + 1, now.month)
        # As saved by a version that set budgets month by month.
        c.execute("DELETE FROM standing_budgets")
        c.execute("DELETE FROM settings WHERE key = 'budgets_standing_v1'")
        c.executemany("INSERT INTO budgets (category_id, month, amount_cents) VALUES (?, ?, ?)", [
            (groceries, last_year, 50000), (groceries, this_month, 60000), (groceries, next_year, 99900),
            (dining, last_year, 20000),            # only an older month: that amount carries on
            (travel, next_year, 30000),            # only a future month: that one is used
            (fuel, this_month, 0)])                # a removed budget stays removed
        c.commit()
        c.close()
        c = db.connect(path)
        got = {r[0]: r[1] for r in c.execute("SELECT category_id, amount_cents FROM standing_budgets")}
        self.assertEqual(got, {groceries: 60000, dining: 20000, travel: 30000})
        L.set_budget(c, groceries, 65000)
        c.close()
        c = db.connect(path)  # converted once only: your later changes are kept
        self.assertEqual(c.execute("SELECT amount_cents FROM standing_budgets WHERE category_id = ?",
                                   (groceries,)).fetchone()[0], 65000)
        c.close()

    def test_api_ignores_any_month(self):
        app = App(db.connect(":memory:"))
        cat = L.find_category(app.conn, "Fuel")["id"]
        body = json.dumps({"category_id": cat, "month": "2026-03", "amount_cents": 20000}).encode()
        self.assertEqual(respond(app, "PUT", "/api/budgets", "", body)[0], 200)
        for month in ("2026-03", "2026-07"):
            status, _, data, _ = respond(app, "GET", "/api/budgets", "month=" + month)
            self.assertEqual(json.loads(data)[0]["budget_cents"], 20000)
        self.assertEqual(respond(app, "POST", "/api/budgets/copy", "", b"{}")[0], 404)


class DebtPaymentTests(unittest.TestCase):
    def test_category_for_new_and_existing_data(self):
        c = db.connect(":memory:")
        self.assertEqual(L.find_category(c, "Debt Payment")["kind"], "expense")
        c.execute("DELETE FROM categories WHERE name = 'Debt Payment'")
        c.execute("DELETE FROM settings WHERE key = 'cat_debt_payment_v1'")  # as in an older version
        db.init_schema(c)
        self.assertEqual(L.find_category(c, "Debt Payment")["group_name"], "Debt")

    def test_loan_and_card_payments_are_recognised(self):
        c = db.connect(":memory:")
        chk = L.add_account(c, "Checking", "checking", 100000)
        for payee in ("NAVIENT STUDENT LOAN PMT", "AUTO LOAN PAYMENT", "CREDIT CARD PAYMENT"):
            t = L.get_transaction(c, L.add_transaction(c, chk, "2026-03-01", -25000, payee))
            self.assertEqual(t["category_name"], "Debt Payment", payee)
        t = L.get_transaction(c, L.add_transaction(c, chk, "2026-03-01", -150000, "Mortgage payment"))
        self.assertEqual(t["category_name"], "Rent / Mortgage")
        # It counts as spending and can have a budget like any other category.
        cat = L.find_category(c, "Debt Payment")["id"]
        L.set_budget(c, cat, 80000)
        b = [x for x in L.budget_status(c, "2026-03") if x["category_id"] == cat][0]
        self.assertEqual((b["budget_cents"], b["spent_cents"]), (80000, 75000))


if __name__ == "__main__":
    unittest.main()
