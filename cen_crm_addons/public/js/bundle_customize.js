// "Customize Bundle" on a draft Quotation or Sales Order.
["Quotation", "Sales Order"].forEach((doctype) => {
	frappe.ui.form.on(doctype, {
		refresh: function (frm) {
			const rows = cen_crm_bundle_rows(frm);
			if (rows.length) {
				frm.add_custom_button(__("Customize Bundle"), () => cen_crm_pick_bundle_row(frm, rows));
			}
		},
	});
});

function cen_crm_bundle_rows(frm) {
	if (frm.is_new() || frm.doc.docstatus !== 0 || !frm.has_perm("write")) return [];

	const with_parts = new Set((frm.doc.packed_items || []).map((p) => p.parent_detail_docname));
	return (frm.doc.items || []).filter((row) => with_parts.has(row.name));
}

function cen_crm_pick_bundle_row(frm, rows) {
	if (frm.is_dirty()) {
		frappe.msgprint(__("Save the document first."));
		return;
	}

	const open_popup = (row) =>
		cen_crm_show_bundle_popup(row.item_code, frm, row.doctype, row.name, (items, dialog) =>
			cen_crm_apply_bundle(frm, row, items, dialog)
		);

	if (rows.length === 1) {
		open_popup(rows[0]);
		return;
	}

	const options = rows.map((row) => `${row.idx}. ${row.item_name}`);
	frappe.prompt(
		{ fieldname: "line", fieldtype: "Select", label: __("Bundle Line"), options: options, reqd: 1 },
		(values) => open_popup(rows[options.indexOf(values.line)]),
		__("Customize Bundle")
	);
}

function cen_crm_apply_bundle(frm, row, items, dialog) {
	const on_order = frm.doctype === "Sales Order";
	const args = { row_name: row.name, new_items_json: JSON.stringify(items) };
	args[on_order ? "sales_order" : "quotation"] = frm.doc.name;

	frappe.call({
		method:
			"cen_crm_addons.api.crm_bundle." +
			(on_order ? "customize_bundle_on_sales_order" : "customize_bundle_on_quotation"),
		args: args,
		freeze: true,
		callback: function (r) {
			if (!r.message) return;
			dialog.hide();
			frappe.show_alert({ message: __("Bundle Customized Successfully"), indicator: "green" });
			frm.reload_doc();
		},
		error: function () {
			dialog.get_primary_btn().prop("disabled", false);
		},
	});
}
