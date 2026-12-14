import frappe


def execute():
    """Add the status field and populate existing payments without saving them."""
    frappe.reload_doc("purpledove_payment", "doctype", "virtual_payment")
    for docstatus, status in ((0, "Draft"), (1, "Submitted"), (2, "Cancelled")):
        # Do not run payment hooks or change the list's Last Updated On order.
        frappe.db.set_value(
            "Virtual Payment", {"docstatus": docstatus}, "status", status, update_modified=False
        )
    frappe.clear_cache(doctype="Virtual Payment")
