from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from purpledove_payment import payment_notifications as notifications


class TestPaymentNotifications(TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True).start()
        self.payment = frappe._dict(
            name="payment-123",
            docstatus=0,
            virtual_wallet="Main Wallet",
            pin_verified_at="2026-12-14 10:00:00",
            pin_verified_by="maker@example.com",
            owner="maker@example.com",
        )
        self.payment.get_doc_before_save = Mock(return_value=None)
        self.payment.has_permission = Mock(return_value=True)
        self.get_all = patch.object(frappe, "get_all", return_value=["approver@example.com"]).start()
        self.get_list = patch.object(frappe, "get_list", return_value=[self.payment]).start()
        self.get_roles = patch.object(frappe, "get_roles", return_value=["Finance Approver"]).start()
        patch.object(frappe, "session", SimpleNamespace(user="approver@example.com")).start()
        self.db = SimpleNamespace(exists=Mock(return_value=False))
        patch.object(frappe, "db", self.db).start()
        self.get_doc = patch.object(frappe, "get_doc").start()
        self.publish = patch.object(frappe, "publish_realtime").start()
        self.role_users = patch.object(
            notifications, "get_users_with_role", return_value=["approver@example.com"]
        ).start()
        patch.object(frappe, "_", side_effect=lambda message: message).start()

    def test_authorized_payment_notifies_every_allowed_approver_after_commit(self):
        self.get_all.return_value = ["approver@example.com", "other@example.com"]

        notifications.payment_updated(self.payment)

        self.assertEqual(self.get_doc.call_count, 2)
        self.assertEqual(
            [call.args[0]["for_user"] for call in self.get_doc.call_args_list],
            ["approver@example.com", "other@example.com"],
        )
        for call in self.publish.call_args_list:
            self.assertEqual(call.args, (notifications.APPROVAL_EVENT,))
            self.assertTrue(call.kwargs["after_commit"])

    def test_ordinary_draft_does_not_notify(self):
        self.payment.pin_verified_at = None

        notifications.payment_updated(self.payment)

        self.get_doc.assert_not_called()
        self.publish.assert_not_called()

    def test_saving_existing_authorized_draft_does_not_repeat_alert(self):
        self.payment.get_doc_before_save.return_value = self.payment.copy()

        notifications.payment_updated(self.payment)

        self.get_doc.assert_not_called()
        self.publish.assert_not_called()

    def test_inaccessible_payments_are_not_sent_to_approvers(self):
        self.payment.has_permission.return_value = False

        notifications.payment_updated(self.payment)

        self.get_doc.assert_not_called()
        self.publish.assert_not_called()

    def test_approval_refreshes_queue_without_new_bell_notification(self):
        self.payment.get_doc_before_save.return_value = self.payment.copy()
        self.payment.docstatus = 1

        notifications.payment_updated(self.payment)

        self.get_doc.assert_not_called()
        self.publish.assert_called_once_with(
            notifications.APPROVAL_EVENT, user="approver@example.com", after_commit=True
        )

    def test_deleted_pending_payment_refreshes_queue(self):
        notifications.payment_deleted(self.payment)

        self.get_doc.assert_not_called()
        self.publish.assert_called_once_with(
            notifications.APPROVAL_EVENT, user="approver@example.com", after_commit=True
        )

    def test_login_backfills_bell_and_returns_only_permission_filtered_queue(self):
        result = notifications.get_pending_payment_notifications()

        self.assertEqual(result, {"payments": [{"name": "payment-123", "wallet_name": "Main Wallet"}]})
        self.get_list.assert_called_once()
        filters = self.get_list.call_args.kwargs["filters"]
        self.assertEqual(filters["docstatus"], 0)
        self.assertEqual(filters["pin_verified_at"], ["is", "set"])
        self.assertEqual(filters["virtual_wallet"], ["is", "set"])
        self.get_doc.return_value.insert.assert_called_once()

    def test_non_approvers_cannot_read_queue_or_create_notifications(self):
        for user, roles in (("maker@example.com", ["System Manager"]), ("Guest", ["Finance Approver"])):
            frappe.session.user = user
            self.get_roles.return_value = roles

            self.assertEqual(notifications.get_pending_payment_notifications(), {"payments": []})

        self.get_list.assert_not_called()
        self.get_doc.assert_not_called()

    def test_read_or_unread_existing_notification_is_not_duplicated_at_login(self):
        self.db.exists.return_value = True

        notifications.get_pending_payment_notifications()

        self.get_doc.assert_not_called()

    def test_notification_escapes_wallet_name_and_links_to_payment(self):
        self.payment.virtual_wallet = '<img src=x onerror="alert(1)">'

        notifications.ensure_notification(self.payment, "approver@example.com")

        values = self.get_doc.call_args.args[0]
        self.assertNotIn("<img", values["subject"])
        self.assertIn("&lt;img", values["subject"])
        self.assertIn("Action Required", values["subject"])
        self.assertEqual(values["document_type"], "Virtual Payment")
        self.assertEqual(values["document_name"], "payment-123")
        self.assertEqual(values["type"], "Alert")
        self.assertTrue(self.get_doc.return_value.insert.call_args.kwargs["ignore_if_duplicate"])

    def test_notification_name_is_stable_per_payment_and_recipient(self):
        notifications.ensure_notification(self.payment, "approver@example.com")
        first_name = self.get_doc.return_value.insert.call_args.kwargs["set_name"]
        notifications.ensure_notification(self.payment, "approver@example.com")
        self.assertEqual(first_name, self.get_doc.return_value.insert.call_args.kwargs["set_name"])
        notifications.ensure_notification(self.payment, "other@example.com")
        self.assertNotEqual(first_name, self.get_doc.return_value.insert.call_args.kwargs["set_name"])

    def test_only_enabled_desk_users_are_recipients(self):
        notifications.get_approvers()

        self.role_users.assert_called_once_with("Finance Approver")
        self.assertEqual(
            self.get_all.call_args.kwargs["filters"],
            {"name": ["in", ["approver@example.com"]], "enabled": 1, "user_type": "System User"},
        )

    # --- payment success popup -------------------------------------------------

    def _stub_money(self):
        patch.object(
            frappe.utils, "fmt_money", side_effect=lambda v, currency=None: f"₦{v:,.2f}"
        ).start()

    def test_submitter_gets_success_popup_in_submit_response_without_socketio(self):
        self._stub_money()
        msgprint = patch.object(frappe, "msgprint").start()

        notifications.notify_payment_success(self.payment, 500.0, 1500.0)

        args, kwargs = msgprint.call_args
        self.assertEqual(
            args[0],
            "₦500.00 was paid from Main Wallet. Current wallet balance: ₦1,500.00.",
        )
        self.assertEqual(kwargs["title"], "Payment Successful")
        self.assertTrue(kwargs["alert"])
        self.assertEqual(kwargs["indicator"], "green")
        # The submitting session already got the HTTP popup, so realtime is
        # reserved for the initiator (a different user here).
        self.publish.assert_called_once()
        self.assertEqual(self.publish.call_args.kwargs["user"], "maker@example.com")

    def test_initiator_watching_elsewhere_is_told_via_realtime_after_commit(self):
        self._stub_money()
        patch.object(frappe, "msgprint").start()

        notifications.notify_payment_success(self.payment, 500.0, 1500.0)

        self.publish.assert_called_once_with(
            notifications.PAYMENT_SUCCESS_EVENT,
            {
                "title": "Payment Successful",
                "message": "₦500.00 was paid from Main Wallet. Current wallet balance: ₦1,500.00.",
                "payment": "payment-123",
            },
            user="maker@example.com",
            after_commit=True,
        )

    def test_approver_who_authorized_the_payment_receives_the_popup_once(self):
        self.payment.pin_verified_by = "approver@example.com"
        self._stub_money()
        msgprint = patch.object(frappe, "msgprint").start()

        notifications.notify_payment_success(self.payment, 500.0, 1500.0)

        msgprint.assert_called_once()
        self.publish.assert_not_called()

    def test_success_flow_is_silent_for_guest_initiator_without_submitter(self):
        self.payment.pin_verified_by = None
        self.payment.owner = "Guest"
        frappe.session.user = "Guest"
        self._stub_money()
        msgprint = patch.object(frappe, "msgprint").start()

        notifications.notify_payment_success(self.payment, 500.0, 1500.0)

        msgprint.assert_not_called()
        self.publish.assert_not_called()
        self.get_doc.assert_not_called()
