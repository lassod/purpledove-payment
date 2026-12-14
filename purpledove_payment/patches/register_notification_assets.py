from purpledove_payment.notification_assets import ensure_notification_assets


def execute():
    """Replace legacy payment reminder includes with the current Desk bundles."""
    ensure_notification_assets()
