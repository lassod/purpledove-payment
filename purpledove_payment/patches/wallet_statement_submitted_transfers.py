import frappe


def execute():
    """Refresh the statement query to include recorded submitted transfers."""
    frappe.reload_doc("purpledove_payment", "report", "wallet_statement_of_account", force=True)
