import frappe


def execute():
    """Apply Finance Approver permissions without removing other custom access."""
    frappe.reload_doc("purpledove_payment", "doctype", "virtual_payment")

    custom_permissions = frappe.get_all(
        "Custom DocPerm",
        filters={"parent": "Virtual Payment"},
        fields=["name", "role", "permlevel", "if_owner"],
    )
    if custom_permissions:
        approver_permission = None
        for permission in custom_permissions:
            if permission.role != "Finance Approver":
                frappe.db.set_value(
                    "Custom DocPerm", permission.name, "submit", 0, update_modified=False
                )
            elif not permission.permlevel and not permission.if_owner:
                approver_permission = permission.name

        values = {"read": 1, "write": 1, "submit": 1}
        if approver_permission:
            frappe.db.set_value(
                "Custom DocPerm", approver_permission, values, update_modified=False
            )
        else:
            frappe.get_doc(
                {
                    "doctype": "Custom DocPerm",
                    "parent": "Virtual Payment",
                    "parenttype": "DocType",
                    "parentfield": "permissions",
                    "role": "Finance Approver",
                    "permlevel": 0,
                    "if_owner": 0,
                    **values,
                }
            ).insert(ignore_permissions=True)

    frappe.clear_cache(doctype="Virtual Payment")
