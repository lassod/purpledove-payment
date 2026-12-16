"""Desk reminders and bell notifications for payments awaiting approval."""

from hashlib import sha256

import frappe
from frappe.utils import escape_html
from frappe.utils.user import get_users_with_role


APPROVER_ROLE = "Finance Approver"
APPROVAL_EVENT = "virtual_payment_approval_changed"
PAYMENT_SUCCESS_EVENT = "virtual_payment_payment_success"


def is_awaiting_approval(doc):
    return bool(
        doc
        and doc.docstatus == 0
        and doc.virtual_wallet
        and doc.pin_verified_at
    )


def get_approvers():
    users = get_users_with_role(APPROVER_ROLE)
    if not users:
        return []
    return frappe.get_all(
        "User",
        filters={"name": ["in", users], "enabled": 1, "user_type": "System User"},
        pluck="name",
    )


def ensure_notification(payment, user):
    # A stable name prevents duplicate bell entries on saves, logins, or
    # concurrent requests, including after the notification has been read.
    digest = sha256(f"{payment.name}\0{user}".encode()).hexdigest()[:32]
    name = f"payment-approval-{digest}"
    if frappe.db.exists("Notification Log", name):
        return

    wallet = escape_html(payment.virtual_wallet)
    frappe.get_doc(
        {
            "doctype": "Notification Log",
            "type": "Alert",
            "subject": (
                f"<b>{escape_html(frappe._('Action Required'))}</b><br>"
                + frappe._("{0} has submitted a Payment, awaiting your approval").format(wallet)
            ),
            "for_user": user,
            "from_user": payment.pin_verified_by or payment.owner,
            "document_type": "Virtual Payment",
            "document_name": payment.name,
        }
    ).insert(ignore_permissions=True, ignore_if_duplicate=True, set_name=name)


def notify_payment_success(payment, amount, new_balance):
    """Tell the user who authorized a payment when the approver releases it."""
    user = payment.pin_verified_by or payment.owner
    if not user or user == "Guest":
        return

    amount_text = frappe.utils.fmt_money(amount, currency="NGN")
    balance_text = frappe.utils.fmt_money(new_balance, currency="NGN")
    wallet = escape_html(payment.virtual_wallet)
    title = frappe._("Payment Successful")
    message = frappe._(
        "{0} was paid from {1}. Current wallet balance: {2}."
    ).format(amount_text, wallet, balance_text)

    # A stable name avoids duplicate success entries if submission callbacks
    # are retried. Notification Log also updates the bell and emits its event.
    digest = sha256(f"payment-success\0{payment.name}\0{user}".encode()).hexdigest()[:32]
    name = f"payment-success-{digest}"
    try:
        if not frappe.db.exists("Notification Log", name):
            frappe.get_doc(
                {
                    "doctype": "Notification Log",
                    "type": "Alert",
                    "subject": f"<b>{escape_html(title)}</b><br>{message}",
                    "for_user": user,
                    "from_user": frappe.session.user,
                    "document_type": "Virtual Payment",
                    "document_name": payment.name,
                }
            ).insert(ignore_permissions=True, ignore_if_duplicate=True, set_name=name)
    except Exception:
        # The bank transfer has already completed; a notification error must
        # never turn a successful transfer into a failed document submission.
        frappe.log_error(
            message=frappe.get_traceback(),
            title=f"Payment Success Notification Error: {payment.name}",
        )

    # The user performing the submit gets the confirmation inside the submit
    # response itself. Server messages travel with the HTTP reply, so the
    # popup no longer depends on socket.io being up on the server.
    submitter = frappe.session.user
    submitter_notified_via_response = bool(submitter and submitter != "Guest")
    if submitter_notified_via_response:
        frappe.msgprint(message, title=title, indicator="green", alert=True)

    # Everyone else (e.g. the initiator watching on another device) is told
    # through the targeted realtime event, which fires only after the
    # successful submit commits. The submitter is excluded to avoid the same
    # toast being delivered twice to one browser session.
    recipients = {user}
    if submitter_notified_via_response:
        recipients.discard(submitter)
    for recipient in recipients:
        frappe.publish_realtime(
            PAYMENT_SUCCESS_EVENT,
            {"title": title, "message": message, "payment": payment.name},
            user=recipient,
            after_commit=True,
        )


def payment_updated(doc, method=None):
    pending = is_awaiting_approval(doc)
    was_pending = is_awaiting_approval(doc.get_doc_before_save())
    if pending == was_pending:
        return

    for user in get_approvers():
        if not doc.has_permission("read", user=user):
            continue
        if pending:
            ensure_notification(doc, user)
        # Only deliver after commit, so a rolled-back payment never alerts users.
        frappe.publish_realtime(APPROVAL_EVENT, user=user, after_commit=True)


def payment_deleted(doc, method=None):
    if is_awaiting_approval(doc):
        for user in get_approvers():
            if doc.has_permission("read", user=user):
                frappe.publish_realtime(APPROVAL_EVENT, user=user, after_commit=True)


@frappe.whitelist(methods=["POST"])
def get_pending_payment_notifications():
    """Return the current user's approval queue when Desk opens or it changes."""
    user = frappe.session.user
    if user == "Guest" or APPROVER_ROLE not in frappe.get_roles(user):
        return {"payments": []}

    # get_list applies the current user's record permissions, unlike get_all.
    payments = frappe.get_list(
        "Virtual Payment",
        filters={
            "docstatus": 0,
            "pin_verified_at": ["is", "set"],
            "virtual_wallet": ["is", "set"],
        },
        fields=["name", "virtual_wallet", "pin_verified_by", "owner"],
        order_by="pin_verified_at desc, name desc",
        limit_page_length=0,
    )
    # Also cover payments authorized before this feature was installed and
    # users who were assigned the approver role after a payment was authorized.
    for payment in payments:
        ensure_notification(payment, user)

    return {"payments": [{"name": p.name, "wallet_name": p.virtual_wallet} for p in payments]}
