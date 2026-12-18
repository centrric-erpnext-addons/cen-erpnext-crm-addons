from collections import Counter

import frappe
from frappe import _

def execute(filters=None):
	columns = get_columns()
	data = get_data(filters)
	chart = get_chart(data)
	report_summary = get_report_summary(data)
	return columns, data, None, chart, report_summary

def get_columns():
	return [
		{
			"label": _("Sales Person"),
			"fieldname": "sales_person",
			"fieldtype": "Data",
			"width": 150
		},
		{
			"label": _("Total Opportunities"),
			"fieldname": "total_opportunities",
			"fieldtype": "Int",
			"width": 160
		},
		{
			"label": _("Total Quotations"),
			"fieldname": "total_quotations",
			"fieldtype": "Int",
			"width": 150
		},
		{
			"label": _("Total Sales Orders"),
			"fieldname": "total_sales_orders",
			"fieldtype": "Int",
			"width": 150
		},
		{
			"label": _("Opp to Quotation %"),
			"fieldname": "opp_to_quotation_perc",
			"fieldtype": "Percent",
			"width": 160,
			"hidden": 1
		},
		{
			"label": _("Opp to Sales Order %"),
			"fieldname": "opp_to_so_percent",
			"fieldtype": "Percent",
			"width": 180
		},
		{
			"label": _("Sales Order Amount"),
			"fieldname": "total_sales_order_payments",
			"fieldtype": "Currency",
			"width": 220
		},
		{
			"label": _("Payments Received on Invoices"),
			"fieldname": "total_invoice_payments",
			"fieldtype": "Currency",
			"width": 240
		}
	]

def get_data(filters):
	data = []

	validate_branch_company(filters)
	opportunity_filters = get_opportunity_filters(filters)
	branch_users = get_branch_users(filters.get("branch"))

	# Quotations, Sales Orders and payments go to whoever made the sale, not to the Opportunity's assignee
	quotation_counts = get_document_counts("Quotation", "custom_cen_branch", filters, branch_users)
	order_counts = get_document_counts("Sales Order", "branch", filters, branch_users)
	order_payments_map, invoice_payments_map = get_payments(filters, branch_users)

	sales_persons = get_sales_persons(
		filters, opportunity_filters, branch_users,
		extra_users=set(quotation_counts) | set(order_counts) | set(order_payments_map) | set(invoice_payments_map),
	)

	for person in sales_persons:
		user = person.user_id
		user_name = person.user_name or user

		# 1. Total Opportunities (Restoring get_all for stability)
		opps = get_user_opportunities(user, filters, opportunity_filters, branch_users)
		total_opportunities = len(opps)

		# 2. Quotations, Sales Orders and Payments made by this user in the period
		total_quotations = quotation_counts.get(user, 0)
		total_sales_orders = order_counts.get(user, 0)
		total_order_payments = order_payments_map.get(user, 0)
		total_invoice_payments = invoice_payments_map.get(user, 0)

		# 3. Ratios: how far this period's opportunities got, whoever made the quotation or order
		opp_quotations, opp_sales_orders = get_opportunity_conversion(opps)
		opp_to_quotation_perc = (opp_quotations / total_opportunities * 100) if total_opportunities > 0 else 0
		opp_to_so_percent = (opp_sales_orders / total_opportunities * 100) if total_opportunities > 0 else 0

		data.append({
			"sales_person": user_name,
			"user_id": user,
			"total_opportunities": total_opportunities,
			"total_quotations": total_quotations,
			"total_sales_orders": total_sales_orders,
			"opp_sales_orders": opp_sales_orders,
			"total_sales_order_payments": total_order_payments,
			"total_invoice_payments": total_invoice_payments,
			"total_payments_received": total_order_payments + total_invoice_payments,
			"opp_to_quotation_perc": opp_to_quotation_perc,
			"opp_to_so_percent": opp_to_so_percent
		})

	return data

def validate_branch_company(filters):
	if filters.get("company") and filters.get("branch"):
		branch_company = frappe.db.get_value("Branch", filters.get("branch"), "custom_cen_default_company")
		if branch_company != filters.get("company"):
			frappe.throw(_("Branch {0} does not belong to company {1}").format(filters.get("branch"), filters.get("company")))

def get_opportunity_filters(filters):
	"""Company condition shared by every Opportunity lookup in this report."""
	opportunity_filters = {}
	if filters.get("company"):
		opportunity_filters["company"] = filters.get("company")
	return opportunity_filters

def get_branch_users(branch):
	if not branch:
		return set()
	return set(frappe.get_all("Branch User", filters={"parent": branch}, pluck="user"))

def in_branch(record_branch, user, branch, branch_users):
	# Records made before branches were rolled out have none; they belong to their user's branch
	return record_branch == branch or (not record_branch and user in branch_users)

def get_document_counts(doctype, branch_field, filters, branch_users):
	"""Documents each user created, by their date, as the list view shows them. Cancelled ones are left out."""
	query_filters = [
		["transaction_date", "between", [filters.get("from_date"), filters.get("to_date")]],
		["docstatus", "<", 2],
	]
	if filters.get("company"):
		query_filters.append(["company", "=", filters.get("company")])
	if filters.get("sales_person"):
		query_filters.append(["owner", "=", filters.get("sales_person")])
	documents = frappe.get_list(
		doctype, filters=query_filters, fields=["owner", branch_field], limit_page_length=0
	)
	branch = filters.get("branch")
	if branch:
		documents = [d for d in documents if in_branch(d.get(branch_field), d.owner, branch, branch_users)]
	return Counter(d.owner for d in documents)

def get_payments(filters, branch_users):
	"""Payments received in the period, credited to the user who created the order that was paid for.

	Returns two totals per user: payments made against Sales Orders, and payments made against Sales Invoices."""
	company_condition = "AND pe.company = %(company)s" if filters.get("company") else ""
	# An invoice payment goes back to the order it was billed from; an invoice without one, to its own creator
	payments = frappe.db.sql(f"""
		SELECT
			payment.amount,
			payment.reference_doctype,
			COALESCE(so.owner, si.owner) AS user_id,
			COALESCE(so.branch, si.branch) AS branch
		FROM (
			SELECT
				per.allocated_amount AS amount,
				per.reference_doctype,
				per.reference_name,
				CASE per.reference_doctype
					WHEN 'Sales Order' THEN per.reference_name
					ELSE (
						SELECT MIN(sii.sales_order) FROM `tabSales Invoice Item` sii
						WHERE sii.parent = per.reference_name
					)
				END AS sales_order
			FROM
				`tabPayment Entry` pe
			JOIN
				`tabPayment Entry Reference` per ON pe.name = per.parent
			WHERE
				pe.docstatus = 1
				AND pe.payment_type = 'Receive'
				AND pe.posting_date BETWEEN %(from_date)s AND %(to_date)s
				AND per.reference_doctype IN ('Sales Order', 'Sales Invoice')
				{company_condition}
		) payment
		LEFT JOIN
			`tabSales Order` so ON so.name = payment.sales_order
		LEFT JOIN
			`tabSales Invoice` si ON payment.reference_doctype = 'Sales Invoice' AND si.name = payment.reference_name
		WHERE
			payment.reference_doctype = 'Sales Order' OR si.docstatus = 1
	""", filters, as_dict=True)

	branch = filters.get("branch")
	order_totals, invoice_totals = {}, {}
	for p in payments:
		if filters.get("sales_person") and p.user_id != filters.get("sales_person"):
			continue
		if branch and not in_branch(p.branch, p.user_id, branch, branch_users):
			continue
		totals = invoice_totals if p.reference_doctype == "Sales Invoice" else order_totals
		totals[p.user_id] = totals.get(p.user_id, 0) + p.amount
	return order_totals, invoice_totals

def get_opportunity_conversion(opps):
	"""Number of quotations and Sales Orders that came out of these opportunities."""
	if not opps:
		return 0, 0
	quotations = frappe.db.get_list("Quotation", filters={
		"opportunity": ["in", [o.name for o in opps]],
		"docstatus": ["<", 2]
	})
	if not quotations:
		return 0, 0
	sales_orders = frappe.db.sql("""
		SELECT COUNT(DISTINCT parent)
		FROM `tabSales Order Item`
		WHERE prevdoc_docname IN %s
		AND docstatus < 2
	""", ([q.name for q in quotations],))[0][0] or 0
	return len(quotations), sales_orders

def get_users(users):
	if not users:
		return []
	return frappe.get_all(
		"User",
		filters={"name": ["in", list(users)]},
		fields=["name as user_id", "full_name as user_name"],
		order_by="full_name asc",
	)

def get_user_opportunities(user, filters, opportunity_filters, branch_users):
	"""Opportunities assigned to the user in the period, narrowed to the company and branch filters."""
	query_filters = {
		"custom_assigned_to": user,
		"creation": ["between", [filters.get("from_date"), filters.get("to_date")]],
		**opportunity_filters
	}
	or_filters = None
	branch = filters.get("branch")
	if branch:
		if user in branch_users:
			# Records made before branches were rolled out have none; they belong to the assignee's branch
			or_filters = [["custom_cen_branch", "=", branch], ["custom_cen_branch", "is", "not set"]]
		else:
			query_filters["custom_cen_branch"] = branch
	return frappe.get_all("Opportunity", filters=query_filters, or_filters=or_filters)

def get_sales_persons(filters, opportunity_filters, branch_users, extra_users):
	"""Users with opportunities in the period plus extra_users. Without a company or branch, lead assignees too."""
	opps = frappe.get_all(
		"Opportunity",
		filters={
			"creation": ["between", [filters.get("from_date"), filters.get("to_date")]],
			"custom_assigned_to": ["is", "set"],
			**opportunity_filters,
		},
		fields=["custom_assigned_to", "custom_cen_branch"],
	)
	branch = filters.get("branch")
	if branch:
		opps = [o for o in opps if in_branch(o.custom_cen_branch, o.custom_assigned_to, branch, branch_users)]
	users = {o.custom_assigned_to for o in opps} | set(extra_users)
	if not (filters.get("company") or branch):
		users |= set(frappe.get_all("Lead", filters={"custom_assigned_to": ["is", "set"]}, pluck="custom_assigned_to"))
	if filters.get("sales_person"):
		users &= {filters.get("sales_person")}
	return get_users(users)

@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_sales_users(doctype, txt, searchfield, start, page_len, filters):
	filters = frappe.parse_json(filters) if filters else {}
	company = filters.get("company")
	branch = filters.get("branch")

	if branch or company:
		# Narrowed to a branch (or every branch of a company): the users assigned to it
		condition = "bu.parent = %(branch)s" if branch else "b.custom_cen_default_company = %(company)s"
		return frappe.db.sql(f"""
			SELECT DISTINCT
				u.name, u.full_name
			FROM
				`tabUser` u
			JOIN
				`tabBranch User` bu ON bu.user = u.name
			JOIN
				`tabBranch` b ON b.name = bu.parent
			WHERE
				u.enabled = 1
				AND {condition}
				AND (u.name LIKE %(txt)s OR u.full_name LIKE %(txt)s)
			ORDER BY
				u.full_name ASC
			LIMIT %(start)s, %(page_len)s
		""", {
			"branch": branch,
			"company": company,
			"txt": f"%%{txt}%%",
			"start": start,
			"page_len": page_len
		})

	return frappe.db.sql("""
		SELECT 
            u.name, u.full_name
		FROM 
            `tabUser` u
		JOIN 
            `tabHas Role` hr ON u.name = hr.parent
		WHERE 
            hr.role = 'Sales Person'
            AND u.enabled = 1
            AND (u.name LIKE %(txt)s OR u.full_name LIKE %(txt)s)
		ORDER BY 
            u.full_name ASC
		LIMIT %(start)s, %(page_len)s
	""", {
		"txt": f"%%{txt}%%",
		"start": start,
		"page_len": page_len
	})

def get_chart(data):
	if not data:
		return None

	labels = [d.get("sales_person") for d in data]
	
	return {
		"data": {
			"labels": labels,
			"datasets": [
				{
					"name": _("Total Opportunities"),
					"values": [d.get("total_opportunities") for d in data]
				},
				{
					"name": _("Total Quotations"),
					"values": [d.get("total_quotations") for d in data]
				}
			]
		},
		"type": "bar",
		"colors": ["#743ee2", "#ff5858"]
	}

def get_report_summary(data):
	if not data:
		return []

	total_opps = sum([d.get("total_opportunities") for d in data])
	total_quotations = sum([d.get("total_quotations") for d in data])
	total_payments = sum([d.get("total_payments_received") for d in data])
	
	total_company_opps = sum(row.get("total_opportunities", 0) for row in data)
	total_company_sos = sum(row.get("opp_sales_orders", 0) for row in data)
	company_yield = (total_company_sos / total_company_opps * 100) if total_company_opps > 0 else 0

	return [
		{
			"value": total_opps,
			"indicator": "Purple",
			"label": _("Total Opportunities"),
			"datatype": "Int",
		},
		{
			"value": total_quotations,
			"indicator": "Red",
			"label": _("Total Quotations"),
			"datatype": "Int",
		},
		{
			"value": company_yield,
			"indicator": "Blue",
			"label": _("Opportunity to Sales Order %"),
			"datatype": "Percent",
		},
		{
			"value": total_payments,
			"indicator": "Green",
			"label": _("Total Company Revenue"),
			"datatype": "Currency",
		}
	]
