"""Run the actual statement query against isolated payment/event fixtures."""

import json
import re
import sqlite3
from pathlib import Path
from unittest import TestCase


REPORT = Path(__file__).parents[1] / "purpledove_payment/report/wallet_statement_of_account/wallet_statement_of_account.json"


class TestWalletStatement(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("CONCAT", -1, lambda *args: "".join(str(a) for a in args))
        self.db.create_function("CONCAT_WS", -1, lambda sep, *args: sep.join(str(a) for a in args if a is not None))
        self.db.executescript("""
            CREATE TABLE `tabVirtual Wallet` (name TEXT, account_number TEXT, balance REAL);
            CREATE TABLE `tabVirtual Payment` (
                name TEXT, modified TEXT, transaction_reference TEXT, amount REAL,
                virtual_wallet TEXT, docstatus INTEGER, destination_account_name TEXT,
                destination_account_number TEXT, destination_bank TEXT, narration TEXT
            );
            CREATE TABLE `tabTransaction History` (
                transaction_reference TEXT, transaction_date TEXT, amount REAL, status TEXT
            );
            CREATE TABLE `tabPurpledove Payment Log` (
                name TEXT, creation TEXT, transaction_reference TEXT, event TEXT, amount REAL,
                account_number TEXT, source_account_name TEXT, source_account_number TEXT,
                source_bank_name TEXT, destination_account_name TEXT,
                destination_account_number TEXT, destination_bank_name TEXT,
                narration TEXT, status TEXT
            );
            INSERT INTO `tabVirtual Wallet` VALUES ('HR', '1234567890', 1000);
        """)
        self.log("opening-credit", "credit-ref", "static_account.transaction.created", amount=1000,
                 creation="2026-01-02 12:00:00")

    def log(self, name, reference, event, amount=100, creation="2026-12-14 15:00:00"):
        inflow = event == "static_account.transaction.created"
        self.db.execute(
            "INSERT INTO `tabPurpledove Payment Log` VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, creation, reference, event, amount, "1234567890", "Sender",
             "external" if inflow else "1234567890", "Bank", "Recipient",
             "1234567890" if inflow else "external", "Bank", "Test transfer", event.split(".")[-1]),
        )

    def payment(self, status="Pending", docstatus=1, wallet="HR", history=True, reference="new-ref"):
        self.db.execute(
            "INSERT INTO `tabVirtual Payment` VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("payment-1", "2026-12-14 15:00:00", reference, 100, wallet, docstatus,
             "Recipient", "external", "Bank", "Test transfer"),
        )
        if history:
            self.db.execute("INSERT INTO `tabTransaction History` VALUES (?, ?, ?, ?)",
                            (reference, "2026-12-14 15:00:00", 100, status))

    def balance(self, amount):
        self.db.execute("UPDATE `tabVirtual Wallet` SET balance = ? WHERE name = 'HR'", (amount,))

    def statement(self):
        query = json.loads(REPORT.read_text())["query"]
        query = re.sub(r"%\((\w+)\)s", r":\1", query)
        return [dict(row) for row in self.db.execute(query, {
            "wallet": "HR", "from_date": "2026-01-01", "to_date": "2026-12-14",
        })]

    def new_rows(self):
        return [row for row in self.statement() if row["reference"] == "new-ref"]

    def test_submitted_payment_is_visible_without_webhook_and_reduces_adjustment(self):
        self.payment()
        self.balance(900)

        rows = self.statement()
        transfer = self.new_rows()

        self.assertEqual(len(transfer), 1)
        self.assertEqual(transfer[0]["debit"], 100)
        self.assertEqual(transfer[0]["status"], "Pending")
        self.assertEqual(transfer[0]["balance"], 900)
        self.assertEqual(rows[-1]["debit"], 100)
        self.assertEqual(rows[-1]["balance"], 900)
        self.assertFalse(any(r["description"].startswith("Balance Reconciliation") for r in rows))

    def test_later_paid_webhook_replaces_fallback_without_double_debit(self):
        self.payment()
        self.balance(900)
        self.assertEqual(sum(r["debit"] for r in self.new_rows()), 100)

        self.log("pending", "new-ref", "transfer.pending")
        self.log("paid", "new-ref", "transfer.paid")
        self.db.execute("UPDATE `tabTransaction History` SET status = 'Successful'")

        rows = self.new_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["debit"], 100)
        self.assertEqual(rows[0]["status"], "paid")

    def test_pending_webhook_and_local_record_are_one_debit(self):
        self.payment()
        self.balance(900)
        self.log("pending", "new-ref", "transfer.pending")

        self.assertEqual(len(self.new_rows()), 1)
        self.assertEqual(self.new_rows()[0]["debit"], 100)

    def test_redelivered_webhooks_with_identical_timestamps_do_not_double_debit(self):
        self.payment(status="Successful")
        self.balance(900)
        self.log("paid-1", "new-ref", "transfer.paid")
        self.log("paid-2", "new-ref", "transfer.paid")

        self.assertEqual(len(self.new_rows()), 1)
        self.assertEqual(self.new_rows()[0]["debit"], 100)

    def test_repeated_local_reference_is_only_one_bank_transfer(self):
        self.payment()
        self.balance(900)
        self.db.execute("""
            INSERT INTO `tabVirtual Payment`
            SELECT 'payment-2', modified, transaction_reference, amount, virtual_wallet,
                   docstatus, destination_account_name, destination_account_number,
                   destination_bank, narration FROM `tabVirtual Payment`
        """)

        self.assertEqual(len(self.new_rows()), 1)
        self.assertEqual(self.statement()[-1]["debit"], 100)

    def test_draft_payment_does_not_enter_statement(self):
        self.payment(docstatus=0)

        self.assertEqual(self.new_rows(), [])
        self.assertEqual(self.statement()[-1]["debit"], 0)

    def test_another_wallets_submitted_payment_is_not_included(self):
        self.payment(wallet="Other Wallet")

        self.assertEqual(self.new_rows(), [])

    def test_submitted_reference_survives_missing_transaction_history(self):
        self.payment(history=False)
        self.balance(900)

        row = self.new_rows()[0]
        self.assertEqual(row["status"], "Submitted")
        self.assertEqual(row["debit"], 100)
        self.assertEqual(row["date_time"], "2026-12-14 15:00:00")

    def test_failed_or_cancelled_history_does_not_add_a_fallback_debit(self):
        self.payment(status="Failed")
        self.assertEqual(self.new_rows(), [])
        self.db.execute("UPDATE `tabTransaction History` SET status = 'Cancelled'")
        self.assertEqual(self.new_rows(), [])

    def test_paid_then_failed_webhook_preserves_debit_and_reversal(self):
        self.payment(status="Failed")
        self.log("paid", "new-ref", "transfer.paid")
        self.log("failed", "new-ref", "transfer.failed", creation="2026-12-14 15:01:00")

        rows = self.new_rows()
        self.assertEqual(sum(r["debit"] for r in rows), 100)
        self.assertEqual(sum(r["credit"] for r in rows), 100)
        self.assertEqual(self.statement()[-1]["balance"], 1000)

    def test_missing_reference_does_not_create_a_payment_entry(self):
        self.payment(reference="", history=False)

        self.assertEqual(self.new_rows(), [])
        self.assertEqual(self.statement()[-1]["debit"], 0)

    def test_missing_webhook_reference_does_not_drop_a_real_credit(self):
        self.log("credit-no-ref", None, "static_account.transaction.created", amount=50)
        self.balance(1050)

        self.assertEqual(self.statement()[-1]["credit"], 1050)
