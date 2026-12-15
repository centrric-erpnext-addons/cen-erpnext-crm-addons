import frappe
import json
from frappe import _
from frappe.utils import flt
def sync_parent_is_bundle(doc, method=None):
    if doc.new_item_code:
        # Check if the parent item has custom_is_product_bundle = 1
        item_is_bundle = frappe.db.get_value("Item", doc.new_item_code, "custom_is_product_bundle")
        
        if not item_is_bundle:
            # Update the item automatically to 1
            frappe.db.set_value("Item", doc.new_item_code, "custom_is_product_bundle", 1)

@frappe.whitelist()
def create_customized_bundle(parent_item_code, new_items_json):
    if not any(frappe.has_permission(dt, "write") for dt in ("Opportunity", "Quotation", "Sales Order")):
        frappe.throw(_("You are not permitted to customize bundles."), frappe.PermissionError)

    items_list = json.loads(new_items_json)
    
    # Ensure Item Group exists
    group_name = "Modified Bundles"
    if not frappe.db.exists("Item Group", group_name):
        # Find a suitable parent
        parent = frappe.db.get_value("Item Group", {"is_group": 1}, "name", order_by="lft asc") or "All Item Groups"
        frappe.get_doc({
            "doctype": "Item Group",
            "item_group_name": group_name,
            "parent_item_group": parent
        }).insert(ignore_permissions=True)
        
    parent_item = frappe.get_doc("Item", parent_item_code)
    
    # Calculate sequence based on the original parent item count
    existing_items = frappe.db.count("Item", filters={"custom_original_bundle_item": parent_item_code})
    seq = existing_items + 1
    
    # Create new Item - Standard naming will be handled by ERPNext series
    new_item = frappe.new_doc("Item")
    new_item.item_name = f"{parent_item.item_name} (Customized-{seq:02d})"
    new_item.description = f"Customized from Original Bundle: {parent_item_code}"
    new_item.item_group = group_name
    new_item.stock_uom = parent_item.stock_uom
    if parent_item.get("gst_hsn_code"):
        new_item.gst_hsn_code = parent_item.gst_hsn_code
    new_item.is_stock_item = 0
    new_item.custom_is_customized_bundle = 1
    new_item.custom_is_product_bundle = 1
    new_item.custom_original_bundle_item = parent_item_code
    new_item.insert(ignore_permissions=True)
    
    # Use the system-generated ID (e.g. ITEM-0004) for subsequent links
    generated_id = new_item.name
    
    # Inherit standard price via Item Price natively - Copy ALL selling price lists
    parent_prices = frappe.get_all("Item Price", filters={"item_code": parent_item_code, "selling": 1}, fields=["price_list", "price_list_rate"])
    for p in parent_prices:
        price_doc = frappe.new_doc("Item Price")
        price_doc.item_code = generated_id
        price_doc.price_list = p["price_list"]
        price_doc.price_list_rate = p["price_list_rate"]
        price_doc.insert(ignore_permissions=True)
        
    # Create Product Bundle
    bundle = frappe.new_doc("Product Bundle")
    bundle.new_item_code = generated_id
    bundle.custom_is_customized_bundle = 1
    bundle.custom_original_bundle_item = parent_item_code
    bundle.description = f"Customized bundle derived from {parent_item_code}"
    
    for item in items_list:
        bundle.append("items", {
            "item_code": item.get("item_code"),
            "qty": float(item.get("qty", 0))
        })
        
    bundle.insert(ignore_permissions=True)
    
    # Add activity log to the Item
    new_item.add_comment("Comment", f"Customized bundle generated from **{parent_item_code}** by {frappe.session.user}")
    
    return generated_id


@frappe.whitelist()
def customize_bundle_on_quotation(quotation, row_name, new_items_json):
    """
    Put a customized copy of a bundle on a line of a draft Quotation, keeping the line's qty and rate.
    Returns the new bundle's item code.
    """
    return _customize_draft("Quotation", quotation, row_name, new_items_json)


@frappe.whitelist()
def customize_bundle_on_sales_order(sales_order, row_name, new_items_json):
    """
    Put a customized copy of a bundle on a line of a draft Sales Order, keeping the line's qty and rate.
    Returns the new bundle's item code.
    """
    return _customize_draft("Sales Order", sales_order, row_name, new_items_json)


def _customize_draft(doctype, name, row_name, new_items_json):
    doc = frappe.get_doc(doctype, name, for_update=True)
    doc.check_permission("write")

    if doc.docstatus != 0:
        frappe.throw(_("The bundle can be customized only while the {0} is a draft.").format(_(doctype)))

    row = next((d for d in doc.items if d.name == row_name), None)
    if not row:
        frappe.throw(_("That line is no longer in {0}. Reload and try again.").format(name))

    # ERPNext finds the ordered alternative of a Quotation by item code, so those lines must keep their item
    if row.get("quotation_item") and any(
        frappe.db.get_value("Quotation Item", row.quotation_item, ["is_alternative", "has_alternative_item"]) or ()
    ):
        frappe.throw(_("A bundle that has alternatives in the Quotation cannot be customized here."))

    old_item_code = row.item_code
    _check_new_items(old_item_code, json.loads(new_items_json))
    new_item_code = create_customized_bundle(old_item_code, new_items_json)

    row.item_code = new_item_code
    # Cleared so that they are filled again from the new item. Qty and rate stay.
    for fieldname in ("item_name", "description", "item_group", "item_tax_template", "item_tax_rate"):
        row.set(fieldname, None)
    doc.save()

    doc.add_comment(
        "Info",
        _("Bundle on line {0} customized: {1} replaced with {2}").format(row.idx, old_item_code, new_item_code),
    )
    return new_item_code


def _check_new_items(bundle_item_code, items):
    bundle = frappe.db.get_value("Product Bundle", {"new_item_code": bundle_item_code, "disabled": 0})
    if not bundle:
        frappe.throw(_("{0} is not a product bundle.").format(bundle_item_code))

    if not items:
        frappe.throw(_("Bundle cannot be empty."))

    if any(flt(d.get("qty")) <= 0 for d in items):
        frappe.throw(_("Every item in the bundle needs a quantity above zero."))

    current = frappe.get_all("Product Bundle Item", filters={"parent": bundle}, fields=["item_code", "qty"])
    as_list = lambda rows: sorted((d.get("item_code"), flt(d.get("qty"))) for d in rows)
    if as_list(items) == as_list(current):
        frappe.throw(_("Nothing was changed in the bundle."))


class CustomizedBundleSalesOrderMixin:
    """
    ERPNext requires a Sales Order line to have the same item as its Quotation line.
    A customized copy of that item's bundle is let through.
    """

    def validate_value(self, fieldname, condition, val2, doc=None, raise_exception=None):
        if fieldname == "item_code" and condition == "=" and doc and doc.get("quotation_item"):
            if is_customized_copy(doc.item_code, val2):
                return
        return super().validate_value(fieldname, condition, val2, doc, raise_exception)


def is_customized_copy(item_code, original_item_code):
    """Is item_code a customized copy of original_item_code, or a copy of such a copy?"""
    seen = set()
    while item_code and item_code not in seen:
        seen.add(item_code)
        item_code = frappe.db.get_value(
            "Item", {"name": item_code, "custom_is_customized_bundle": 1}, "custom_original_bundle_item"
        )
        if item_code == original_item_code:
            return True
    return False
