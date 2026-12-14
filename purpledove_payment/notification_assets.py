"""Keep the site's explicit Desk includes on the current payment reminder."""

import frappe
from frappe.installer import update_site_config


ASSETS = {
    "app_include_js": "payment_approval_notifications.bundle.js",
    "app_include_css": "payment_approval_notifications.bundle.css",
}


def _is_payment_reminder_asset(asset):
    if not isinstance(asset, str):
        return False
    filename = asset.split("?", 1)[0].split("#", 1)[0].rsplit("/", 1)[-1]
    return filename == "payment_approval_notifications.js" or (
        filename.startswith("payment_approval_notifications.bundle.")
        and filename.endswith((".js", ".css"))
    )


def _sync_assets(include):
    for key, asset in ASSETS.items():
        configured = frappe.conf.get(key)
        entries = [configured] if isinstance(configured, str) else list(configured or [])
        entries = [entry for entry in entries if not _is_payment_reminder_asset(entry)]
        if include:
            entries.append(asset)
        if entries != (configured or []):
            update_site_config(key, entries)


def ensure_notification_assets():
    """Register the current bundles even when older app hooks remain cached."""
    _sync_assets(include=True)


def remove_notification_assets():
    """Remove only this app's explicit includes before it is uninstalled."""
    _sync_assets(include=False)
