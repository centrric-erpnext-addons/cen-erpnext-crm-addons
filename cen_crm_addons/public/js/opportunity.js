frappe.ui.form.on('Opportunity Item', {
    item_code: function (frm, cdt, cdn) {
        let row = frappe.get_doc(cdt, cdn);
        if (row.item_code) {
            // Fetch rate dynamically based on user's default/permitted selling price list
            frappe.call({
                method: "cen_crm_addons.api.opportunity_details.get_opportunity_item_price",
                args: { item_code: row.item_code },
                callback: function(r) {
                    if (r.message !== undefined) {
                        frappe.model.set_value(cdt, cdn, "rate", r.message);
                    }
                }
            });
        }
    },
    custom_view_bundle: function (frm, cdt, cdn) {
        let row = frappe.get_doc(cdt, cdn);
        // Ensure it's marked as a bundle either by Checkbox int (1) or string ("1")
        if (row.item_code && (row.custom_is_bundle == 1 || row.custom_is_bundle == true || row.custom_is_bundle == "1")) {
            cen_crm_show_bundle_popup(row.item_code, frm, cdt, cdn);
        }
    }
});

frappe.ui.form.on('Opportunity', {
    refresh: function (frm) {
        // Add WhatsApp Chat Redirection Button
        if (frm.doc.custom_wa_chat_link) {
            setTimeout(() => {
                if (frm.page.wrapper.find('.wa-chat-icon').length === 0) {
                    let btn = $(`<button class="btn btn-default wa-chat-icon" title="Chat on WhatsApp" style="background: transparent; border: none; box-shadow: none; padding: 4px 8px; margin-right: 5px;">
                        <i class="fa fa-whatsapp" style="color: #25D366; font-size: 26px;"></i>
                    </button>`).on('click', function() {
                        window.open(frm.doc.custom_wa_chat_link, '_blank');
                    });
                    
                    // prepend to the page actions header so it sits next to other icons
                    frm.page.wrapper.find('.page-actions').prepend(btn);
                }
            }, 200);
        }

        if (!frm.is_new()) {
            // Clear the HTML wrappers instantly to prevent state leakage from previously viewed Opportunities
            $(frm.fields_dict.custom_quotation_html.wrapper).empty();
            $(frm.fields_dict.custom_sales_order_html.wrapper).empty();
            $(frm.fields_dict.custom_sales_invoices_html.wrapper).empty();
            
            frappe.call({
                method: "cen_crm_addons.api.opportunity_details.get_linked_documents",
                args: { opportunity_name: frm.doc.name },
                callback: function (r) {
                    if (r.message) {
                        let data = r.message || {};
                        let has_quotations = data.quotations && data.quotations.length > 0;
                        let has_sales_orders = data.sales_orders && data.sales_orders.length > 0;
                        let has_sales_invoices = data.sales_invoices && data.sales_invoices.length > 0;

                        if (has_quotations) {
                            let q_html = cen_crm_generate_docs_html(data.quotations, 'quotation');
                            $(frm.fields_dict.custom_quotation_html.wrapper).html(q_html);
                        }

                        if (has_sales_orders) {
                            let so_html = cen_crm_generate_docs_html(data.sales_orders, 'sales order');
                            $(frm.fields_dict.custom_sales_order_html.wrapper).html(so_html);

                            // Consolidated Payment Entry Generator
                            frm.add_custom_button(__('Payment Entry'), function() {
                                frappe.model.open_mapped_doc({
                                    method: 'cen_crm_addons.api.sales_order_hooks.get_consolidated_payment_entry_data',
                                    frm: frm
                                });
                            }, __('Create'));
                        }

                        if (has_sales_invoices) {
                            let si_html = cen_crm_generate_docs_html(data.sales_invoices, 'sales invoice');
                            $(frm.fields_dict.custom_sales_invoices_html.wrapper).html(si_html);
                        }
                    }
                }
            });

            // Set Status Header Buttons (Dropdown)
            if (!frm.doc.__islocal) {
                const statuses = ["Replied", "To be quoted", "Quotation Sent"];
                
                statuses.forEach(status => {
                    frm.page.add_inner_button(__(status), () => {
                        frm.set_value('status', status);
                        frm.save().then(() => {
                            frappe.show_alert({
                                message: __(`Status updated to {0}`, [status]),
                                indicator: 'green'
                            });
                        });
                    }, __('Set Status'));
                });

                // Smart Quotation Flow
                // Remove all predefined inner options to "empty out" the Create button 
                // without destroying the parent, preventing Frappe from re-rendering them.
                setTimeout(() => {
                    frm.page.remove_inner_button('Quotation', 'Create');
                    frm.page.remove_inner_button('Supplier Quotation', 'Create');
                    frm.page.remove_inner_button('Request For Quotation', 'Create');
                    frm.page.remove_inner_button('Customer', 'Create');
                }, 200);


                frappe.db.get_list('Quotation', {
                    filters: {
                        opportunity: frm.doc.name,
                        docstatus: ['in', [0, 1]]
                    },
                    fields: ['name'],
                    limit: 1
                }).then(records => {
                    if (records && records.length > 0) {
                        // Active Quotation exists
                        let active_quotation = records[0].name;
                        frm.add_custom_button(__('View Active Quotation'), () => {
                            frappe.set_route('Form', 'Quotation', active_quotation);
                        });
                    } else {
                        // No active Quotation, allow creation
                        let btn = frm.add_custom_button(__('Create Quotation'), () => {
                            frappe.model.open_mapped_doc({
                                method: 'erpnext.crm.doctype.opportunity.opportunity.make_quotation',
                                frm: frm
                            });
                        });

                        // Apply primary style for emphasis
                        btn.removeClass('btn-default').addClass('btn-primary');
                    }
                });
            }
        }
    }
});






function cen_crm_generate_docs_html(docs, doctype_label) {
    let ht = `<div class="row" style="margin-top: 10px; padding: 10px;">`;
    docs.forEach(doc => {
        let status_class = "secondary";
        let s = (doc.status || "").toLowerCase();

        if (s.includes('open') || s.includes('draft')) status_class = "orange";
        else if (s.includes('submit') || s.includes('paid')) status_class = "green";
        else if (s.includes('cancel')) status_class = "red";
        else status_class = "blue";

        let link_doctype_url_part = doctype_label === 'quotation' ? 'quotation' : doctype_label === 'sales order' ? 'sales-order' : 'sales-invoice';
        let display_date = doc.transaction_date ? frappe.datetime.str_to_user(doc.transaction_date).split(' ')[0] : 'No Date';

        let badges_html = '';
        if (doctype_label === 'quotation') {
            badges_html = `<span class="badge" style="background-color: var(--${status_class}-100); color: var(--${status_class}-600);">${doc.status || 'Unknown'}</span>`;
        } else if (doctype_label === 'sales invoice') {
            let outstanding = flt(doc.outstanding_amount);
            let payment_text = "Unpaid";
            let pay_color = "orange";
            let outstanding_html = "";
            
            if (outstanding <= 0) {
                payment_text = "Paid";
                pay_color = "green";
            } else if (outstanding === flt(doc.grand_total)) {
                payment_text = "Unpaid";
                pay_color = "orange";
            } else {
                payment_text = "Partially Paid";
                pay_color = "yellow";
                let formatted_out = format_currency(outstanding, doc.currency);
                outstanding_html = `<span style="font-size: 11px; color: var(--text-muted); font-weight: 500; margin-top: 2px;">Due: ${formatted_out}</span>`;
            }
            
            badges_html = `
                <div style="display: flex; flex-direction: column; gap: 6px; align-items: flex-end;">
                    <span class="badge" style="background-color: var(--${status_class}-100); color: var(--${status_class}-600); width: max-content;">
                        <i class="fa fa-file-text-o text-muted" style="margin-right: 4px;"></i> Status: ${doc.status || 'Unknown'}
                    </span>
                    <div style="display: flex; flex-direction: column; align-items: flex-end; gap: 2px;">
                        <span class="badge" style="background-color: var(--${pay_color}-100); color: var(--${pay_color}-600); width: max-content;">
                            <i class="fa fa-credit-card text-muted" style="margin-right: 4px;"></i> Payment: ${payment_text}
                        </span>
                        ${outstanding_html}
                    </div>
                </div>
            `;
        } else {
            // Sales Order Specific Statuses
            let so_status = (doc.status || "").toLowerCase();
            
            if (so_status === "cancelled") {
                badges_html = `
                    <div style="display: flex; flex-direction: column; gap: 6px; align-items: flex-end;">
                        <span class="badge" style="background-color: var(--red-100); color: var(--red-600); width: max-content; font-weight: bold; padding: 5px 10px;">
                            <i class="fa fa-ban" style="margin-right: 4px;"></i> Cancelled
                        </span>
                    </div>
                `;
            } else {
                let picking = doc.custom_picking_status || "Pending";
                let payment = doc.custom_payment_status || "Unpaid";
                let delivery = doc.delivery_status || "Not Delivered";
    
                let pick_color = "gray";
                let p_lower = picking.toLowerCase();
                if (p_lower.includes("completed") || p_lower.includes("packed")) pick_color = "green";
                else if (p_lower.includes("pending")) pick_color = "orange";
                else if (p_lower.includes("progress")) pick_color = "blue";
    
                let outstanding = flt(doc.due_amount);
                let payment_text = doc.custom_payment_status || "Unpaid";
                let pay_color = "orange";
                let outstanding_html = "";
                
                let pay_lower = payment_text.toLowerCase();
                if (pay_lower === "paid") {
                    pay_color = "green";
                } else if (pay_lower === "unpaid") {
                    pay_color = "orange";
                } else if (pay_lower === "cancelled") {
                    pay_color = "gray";
                } else {
                    pay_color = "yellow";
                    let formatted_out = format_currency(outstanding, doc.currency);
                    outstanding_html = `<span style="font-size: 11px; color: var(--text-muted); font-weight: 500; margin-top: 2px;">Due: ${formatted_out}</span>`;
                }
    
                let del_color = "gray";
                let d_lower = delivery.toLowerCase();
                if (d_lower === "delivered") del_color = "green";
                else if (d_lower.includes("not delivered") || d_lower.includes("pending")) del_color = "orange";
                else if (d_lower.includes("partially")) del_color = "yellow";
    
                badges_html = `
                    <div style="display: flex; flex-direction: column; gap: 6px; align-items: flex-end;">
                        <span class="badge" style="background-color: var(--${pick_color}-100); color: var(--${pick_color}-600); width: max-content;">
                            <i class="fa fa-cube text-muted" style="margin-right: 4px;"></i> Picking: ${picking}
                        </span>
                        <div style="display: flex; flex-direction: column; align-items: flex-end; gap: 2px;">
                            <span class="badge" style="background-color: var(--${pay_color}-100); color: var(--${pay_color}-600); width: max-content;">
                                <i class="fa fa-credit-card text-muted" style="margin-right: 4px;"></i> Payment: ${payment_text}
                            </span>
                            ${outstanding_html}
                        </div>
                        <span class="badge" style="background-color: var(--${del_color}-100); color: var(--${del_color}-600); width: max-content;">
                            <i class="fa fa-truck text-muted" style="margin-right: 4px;"></i> Delivery: ${delivery}
                        </span>
                    </div>
                `;
            }
        }

        let packing_attachment_html = '';
        if (doctype_label === 'sales order' && doc.custom_packing_image) {
            let filename = doc.custom_packing_image.split('/').pop();
            packing_attachment_html = `
                <div style="margin-top: 15px; border-top: 1px solid var(--gray-200); padding-top: 12px;">
                    <strong style="font-size: 12px; color: var(--text-muted); display: block; margin-bottom: 8px;">Packing Attachment:</strong>
                    <a href="${doc.custom_packing_image}" target="_blank" style="display: inline-flex; align-items: center; gap: 6px; font-size: 12px; background: var(--gray-100); padding: 6px 10px; border-radius: 4px; border: 1px solid var(--gray-200); color: var(--text-color); text-decoration: none; width: max-content;" onclick="event.stopPropagation();">
                        <i class="fa fa-paperclip text-muted" style="font-size: 13px;"></i> <span style="text-overflow: ellipsis; overflow: hidden; white-space: nowrap;">${filename}</span>
                    </a>
                </div>
            `;
        }

        ht += `
        <div class="col-md-6 mb-3">
            <a href="/app/${link_doctype_url_part}/${doc.name}" class="card border" style="text-decoration: none; color: inherit; padding: 15px; border-radius: 8px; display: block; box-shadow: 0 1px 3px rgba(0,0,0,0.05); transition: 0.2s;">
                <div class="d-flex justify-content-between align-items-start">
                    <div style="display: flex; flex-direction: column; gap: 4px;">
                        <h5 style="margin: 0; font-weight: bold; color: var(--primary); font-size: 15px; display: flex; align-items: center; gap: 8px;">
                            ${doc.name}
                            <button class="btn btn-xs btn-default" style="padding: 2px 6px;" onclick="event.stopPropagation(); event.preventDefault(); window.open('/app/print/${doctype_label === 'quotation' ? 'Quotation' : doctype_label === 'sales order' ? 'Sales Order' : 'Sales Invoice'}/${doc.name}', '_blank');" title="Print">
                                <i class="fa fa-print text-muted"></i>
                            </button>
                        </h5>
                        <div class="text-muted" style="font-size: 12px;">
                            <i class="fa fa-calendar" style="width: 14px; text-align: center;"></i> ${display_date}
                        </div>
                        ${(doctype_label === 'quotation' && doc.custom_revision_reason) ? `
                            <div style="margin-top: 5px; line-height: 1.4;">
                                <span style="color: #d9534f; font-size: 11px;">
                                    <b>Revision Reason:</b> ${doc.custom_revision_reason}
                                </span>
                            </div>
                        ` : ''}
                    </div>
                    <div style="display: flex; flex-direction: column; align-items: flex-end; gap: 8px;">
                        ${badges_html}
                        <div style="font-weight: 600; font-size: 15px; color: var(--text-color);">
                            ${format_currency(doc.grand_total, doc.currency)}
                        </div>
                    </div>
                </div>
                ${packing_attachment_html}
            </a>
        </div>`;
    });
    ht += `</div>`;

    // Bottom Section: Payment Details (For Sales Orders and Sales Invoices)
    if (doctype_label === 'sales order' || doctype_label === 'sales invoice') {
        let all_payments = [];
        docs.forEach(doc => {
            if (doc.payment_entries && doc.payment_entries.length > 0) {
                doc.payment_entries.forEach(pe => {
                    pe.ref_name = doc.name;
                    pe.ref_doctype = doctype_label === 'sales order' ? 'sales-order' : 'sales-invoice';
                    pe.ref_currency = doc.currency;
                    all_payments.push(pe);
                });
            }
        });

        if (all_payments.length > 0) {
            ht += `<div style="margin-top: 15px; padding: 10px;">
                    <h6 style="color: var(--text-muted); font-weight: bold; margin-bottom: 15px; text-transform: uppercase; letter-spacing: 0.5px; border-bottom: 2px solid var(--gray-200); padding-bottom: 8px;">
                        <i class="fa fa-credit-card"></i> Payment Details
                    </h6>
                    <div class="row">`;

            all_payments.forEach(pe => {
                let amount_formatted = format_currency(pe.paid_amount, pe.ref_currency);
                let mode = pe.mode_of_payment || 'Unknown Mode';

                let pe_attachments = '';
                if (pe.files && pe.files.length > 0) {
                    pe_attachments += `<div style="margin-top: 12px; padding-top: 8px;">
                        <strong style="font-size: 12px; color: var(--text-muted); display: block; margin-bottom: 8px;">Payment Attachments:</strong>
                        <div style="display: flex; flex-direction: column; gap: 6px;">`;
                    pe.files.forEach(f => {
                        pe_attachments += `<a href="${f.file_url}" target="_blank" style="display: inline-flex; align-items: center; gap: 6px; font-size: 12px; background: var(--gray-100); padding: 6px 10px; border-radius: 4px; border: 1px solid var(--gray-200); color: var(--text-color); text-decoration: none; width: max-content;" onclick="event.stopPropagation();">
                            <i class="fa fa-paperclip text-muted" style="font-size: 13px;"></i> <span style="text-overflow: ellipsis; overflow: hidden; white-space: nowrap;">${f.file_name}</span>
                        </a>`;
                    });
                    pe_attachments += `</div></div>`;
                } else {
                    pe_attachments = `<div style="margin-top: 12px; padding: 10px; background: var(--bg-light); border-radius: 6px; border: 1px dashed var(--gray-300); text-align: center; font-size: 12px; color: var(--text-muted);">
                         <i class="fa fa-image text-extra-muted" style="font-size: 18px; margin-bottom: 4px; display: block;"></i> No receipt attached
                     </div>`;
                }

                ht += `<div class="col-md-4 mb-3">
                    <div class="card border" style="padding: 15px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.03); background: #ffffff;">
                        <div style="display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px;">
                            <div style="display: flex; flex-direction: column; gap: 4px;">
                                <a href="/app/payment-entry/${pe.name}" style="font-size: 14px; font-weight: bold; color: var(--primary); text-decoration: none;">${pe.name}</a>
                                <a href="/app/${pe.ref_doctype}/${pe.ref_name}" style="font-size: 12px; font-weight: 600; color: var(--text-muted); text-decoration: none;">Ref: ${pe.ref_name}</a>
                            </div>
                            <div style="display: flex; flex-direction: column; gap: 4px;">
                                <span class="badge" style="background-color: var(--blue-100); color: var(--blue-600); font-size: 11px; width: max-content; white-space: normal; text-align: left; line-height: 1.4;">${mode}</span>
                                <strong style="color: var(--green-600); font-size: 15px;">${amount_formatted}</strong>
                            </div>
                        </div>
                        ${pe_attachments}
                    </div>
                </div>`;
            });

            ht += `</div></div>`;
        }
    }

    return ht;
}

frappe.ui.form.on('Opportunity', {
    custom_location_details_add: function(frm, cdt, cdn) {
        if (frm.doc.contact_mobile) {
            frappe.model.set_value(cdt, cdn, 'custom_delivery_contact', frm.doc.contact_mobile);
        } else if (frm.doc.opportunity_from && frm.doc.party_name) {
            frappe.db.get_value(frm.doc.opportunity_from, frm.doc.party_name, 'mobile_no')
                .then(r => {
                    if (r && r.message && r.message.mobile_no) {
                        frappe.model.set_value(cdt, cdn, 'custom_delivery_contact', r.message.mobile_no);
                    }
                });
        }
    }
});

frappe.ui.form.on('Delivery Info Detail', {
    form_render: function(frm, cdt, cdn) {
        let row = frappe.get_doc(cdt, cdn);
        // Only auto-fill if it's currently empty
        if (!row.custom_delivery_contact) {
            if (frm.doc.contact_mobile) {
                frappe.model.set_value(cdt, cdn, 'custom_delivery_contact', frm.doc.contact_mobile);
            } else if (frm.doc.opportunity_from && frm.doc.party_name) {
                frappe.db.get_value(frm.doc.opportunity_from, frm.doc.party_name, 'mobile_no')
                    .then(r => {
                        if (r && r.message && r.message.mobile_no) {
                            frappe.model.set_value(cdt, cdn, 'custom_delivery_contact', r.message.mobile_no);
                        }
                    });
            }
        }
    }
});
