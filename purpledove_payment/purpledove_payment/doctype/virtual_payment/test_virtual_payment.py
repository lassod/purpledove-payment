# Copyright (c) 2025, Ejiroghene Douglas Dominic and Contributors
# See license.txt

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from purpledove_payment.patches.finance_approver_virtual_payment import execute as migrate_permissions
from purpledove_payment.purpledove_payment.doctype.virtual_payment.virtual_payment import (
    VirtualPayment,
)


class TestVirtualPayment(TestCase):
    """Exercise approval without a database or requests to the banking provider."""

    def setUp(self):
        self.payment = object.__new__(VirtualPayment)
        self.payment.docstatus = 0
        self.payment.destination_account_name = "Verified Beneficiary"
        self.payment.virtual_wallet = None
        self.payment.pin_verified_at = None
        self.payment.pin_verified_by = None
        self.payment.amount = 100
        self.payment.save = Mock()
        self.payment.execute_payment = Mock(return_value={"success": True})
        self.payment.verify_transaction_pin = Mock(return_value={"success": True})
        self.payment.validate_balance_for_wallet = Mock(return_value={"success": True})
        self.addCleanup(patch.stopall)
        patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True).start()
        patch.object(frappe, "session", SimpleNamespace(user="maker@example.com")).start()
        self.get_roles = patch.object(frappe, "get_roles", return_value=["System Manager"]).start()
        patch.object(frappe, "throw", side_effect=self.raise_error).start()
        patch("requests.get", side_effect=AssertionError("Unexpected banking request")).start()
        patch("requests.post", side_effect=AssertionError("Unexpected banking request")).start()
        patch(
            "purpledove_payment.purpledove_payment.doctype.virtual_payment.virtual_payment.fmt_money",
            return_value="NGN 100.00",
        ).start()
        patch(
            "purpledove_payment.purpledove_payment.doctype.virtual_payment.virtual_payment.now_datetime",
            return_value=datetime(2026, 12, 10, 12),
        ).start()

    @staticmethod
    def raise_error(message, exc=frappe.ValidationError):
        raise exc(message)

    def test_valid_pin_saves_draft_without_transfer(self):
        result = self.payment.authorize_payment("1234", "Test Wallet")

        self.assertTrue(result["success"])
        self.assertEqual(result["docstatus"], 0)
        self.assertEqual(self.payment.docstatus, 0)
        self.assertEqual(self.payment.virtual_wallet, "Test Wallet")
        self.assertEqual(self.payment.pin_verified_by, "maker@example.com")
        self.assertIsNotNone(self.payment.pin_verified_at)
        self.payment.save.assert_called_once_with()
        self.payment.execute_payment.assert_not_called()
        self.payment.verify_transaction_pin.assert_called_once_with("Test Wallet", "1234")

    def test_invalid_pin_does_not_authorize_or_transfer(self):
        self.payment.verify_transaction_pin.return_value = {"success": False, "error": "Incorrect PIN"}

        result = self.payment.authorize_payment("0000", "Test Wallet")

        self.assertFalse(result["success"])
        self.assertIsNone(self.payment.pin_verified_at)
        self.payment.save.assert_not_called()
        self.payment.execute_payment.assert_not_called()

    def test_non_approvers_cannot_submit(self):
        for roles in (["System Manager"], ["Accounts Manager"], ["Guest"], []):
            with self.subTest(roles=roles):
                self.get_roles.return_value = roles
                with self.assertRaisesRegex(frappe.PermissionError, "Only a Finance Approver"):
                    self.payment.before_submit()
        self.payment.execute_payment.assert_not_called()

    def test_finance_approver_can_submit_authorized_payment(self):
        self.get_roles.return_value = ["Finance Approver"]
        self.payment.virtual_wallet = "Test Wallet"
        self.payment.pin_verified_at = "2026-12-10 12:00:00"

        self.payment.before_submit()
        self.payment.on_submit()

        self.payment.execute_payment.assert_called_once_with()

    def test_finance_approver_cannot_release_payment_without_pin(self):
        self.get_roles.return_value = ["Finance Approver"]

        self.payment.before_submit()
        with self.assertRaisesRegex(frappe.ValidationError, "never authorized"):
            self.payment.on_submit()

        self.payment.execute_payment.assert_not_called()

    def test_transfer_failure_rejects_submission(self):
        self.get_roles.return_value = ["Finance Approver"]
        self.payment.virtual_wallet = "Test Wallet"
        self.payment.pin_verified_at = "2026-12-10 12:00:00"
        self.payment.execute_payment.return_value = {"success": False, "error": "Insufficient funds"}

        self.payment.before_submit()
        with self.assertRaisesRegex(frappe.ValidationError, "Transfer failed"):
            self.payment.on_submit()

    def test_only_finance_approver_has_standard_submit_permission(self):
        definition = json.loads(Path(__file__).with_name("virtual_payment.json").read_text())
        permissions = definition["permissions"]

        self.assertEqual([row["role"] for row in permissions if row.get("submit")], ["Finance Approver"])
        manager = next(row for row in permissions if row["role"] == "System Manager")
        self.assertEqual(manager["create"], 1)
        self.assertEqual(manager["write"], 1)

    def test_display_status_follows_document_lifecycle_without_releasing_funds(self):
        self.payment.status = "Submitted"
        self.payment.validate()
        self.assertEqual(self.payment.status, "Draft")

        # PIN authorization is still a draft awaiting the approver's submit.
        self.payment.pin_verified_at = datetime(2026, 12, 14, 12)
        self.payment.validate()
        self.assertEqual(self.payment.status, "Draft")

        self.payment.docstatus = 1
        self.payment.validate()
        self.assertEqual(self.payment.status, "Submitted")

        self.payment.docstatus = 2
        self.payment.before_cancel()
        self.assertEqual(self.payment.status, "Cancelled")
        self.payment.execute_payment.assert_not_called()


class TestVirtualPaymentApprovalMigration(TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        self.reload_doc = patch.object(frappe, "reload_doc").start()
        self.get_all = patch.object(frappe, "get_all", return_value=[]).start()
        self.get_doc = patch.object(frappe, "get_doc").start()
        self.db = SimpleNamespace(set_value=Mock())
        patch.object(frappe, "db", self.db).start()
        self.clear_cache = patch.object(frappe, "clear_cache").start()

    def test_standard_permissions_are_reloaded_without_adding_custom_permissions(self):
        migrate_permissions()

        self.reload_doc.assert_called_once_with("purpledove_payment", "doctype", "virtual_payment")
        self.get_doc.assert_not_called()
        self.db.set_value.assert_not_called()
        self.clear_cache.assert_called_once_with(doctype="Virtual Payment")

    def test_existing_custom_access_is_preserved_and_approver_is_added(self):
        self.get_all.return_value = [
            frappe._dict(name="manager-permission", role="System Manager", permlevel=0, if_owner=0),
            frappe._dict(name="maker-permission", role="Accounts User", permlevel=0, if_owner=0),
        ]

        migrate_permissions()

        for name in ("manager-permission", "maker-permission"):
            self.db.set_value.assert_any_call(
                "Custom DocPerm", name, "submit", 0, update_modified=False
            )
        values = self.get_doc.call_args.args[0]
        self.assertEqual(values["role"], "Finance Approver")
        self.assertEqual((values["read"], values["write"], values["submit"]), (1, 1, 1))
        self.get_doc.return_value.insert.assert_called_once_with(ignore_permissions=True)

    def test_existing_approver_permission_is_updated_without_duplicate(self):
        self.get_all.return_value = [
            frappe._dict(name="approver-permission", role="Finance Approver", permlevel=0, if_owner=0),
        ]

        migrate_permissions()

        self.db.set_value.assert_called_once_with(
            "Custom DocPerm",
            "approver-permission",
            {"read": 1, "write": 1, "submit": 1},
            update_modified=False,
        )
        self.get_doc.assert_not_called()
