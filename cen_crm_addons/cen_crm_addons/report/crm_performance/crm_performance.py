from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import flt

from cen_crm_addons.api.payable_amount import sql_payable_amount

EXCLUDED_USERS = {"Administrator", "Guest"}

CRM_ORDER_LINK_SQL = """
	SELECT
		soi.parent AS order_name,
		MIN(qt.opportunity) AS opportunity
	FROM `tabSales Order Item` soi
	JOIN `tabQuotation` qt ON qt.name = soi.prevdoc_docname
	WHERE IFNULL(qt.opportunity, '') != ''
	GROUP BY soi.parent
"""

CRM_INVOICE_LINK_SQL = """
	SELECT
		sii.parent AS invoice_name,
		MIN(sii.sales_order) AS sales_order,
		MIN(qt.opportunity) AS opportunity
	FROM `tabSales Invoice Item` sii
	JOIN `tabSales Order Item` soi ON soi.parent = sii.sales_order
	JOIN `tabQuotation` qt ON qt.name = soi.prevdoc_docname
	WHERE IFNULL(sii.sales_order, '') != ''
		AND IFNULL(qt.opportunity, '') != ''
	GROUP BY sii.parent
"""


def execute(filters=None):
	filters = frappe._dict(filters or {})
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
			"width": 150,
		},
		{
			"label": _("Total Opportunities"),
			"fieldname": "total_opportunities",
			"fieldtype": "Int",
			"width": 160,
		},
		{
			"label": _("Total Quotations"),
			"fieldname": "total_quotations",
			"fieldtype": "Int",
			"width": 150,
		},
		{
			"label": _("Total Sales Orders"),
			"fieldname": "total_sales_orders",
			"fieldtype": "Int",
			"width": 150,
		},
		{
			"label": _("Total Sales Order Value"),
			"fieldname": "total_sales_order_amount",
			"fieldtype": "Currency",
			"width": 180,
		},
		{
			"label": _("Opp to Quotation %"),
			"fieldname": "opp_to_quotation_perc",
			"fieldtype": "Percent",
			"width": 160,
			"hidden": 1,
		},
		{
			"label": _("Opp to Sales Order %"),
			"fieldname": "opp_to_so_percent",
			"fieldtype": "Percent",
			"width": 180,
		},
		{
			"label": _("Total Sales Invoices"),
			"fieldname": "total_sales_invoices",
			"fieldtype": "Int",
			"width": 160,
		},
		{
			"label": _("Sales Invoice Amount"),
			"fieldname": "total_sales_invoice_amount",
			"fieldtype": "Currency",
			"width": 180,
		},
		{
			"label": _("Payments Received on Invoices"),
			"fieldname": "total_invoice_payments",
			"fieldtype": "Currency",
			"width": 240,
		},
	]


def get_data(filters):
	validate_branch_company(filters)
	branch_users = get_branch_users(filters.get("branch"))
	allowed = get_viewer_permissions()

	opps_by_user = get_opportunities_by_user(filters, branch_users, allowed)
	quotation_counts = get_quotation_counts(filters, branch_users, allowed)
	order_counts, order_amounts = get_order_totals(filters, branch_users, allowed)
	invoice_counts, invoice_amounts = get_invoice_totals(filters, branch_users, allowed)
	payments_map = get_payments(filters, branch_users, allowed)

	active_users = (
		set(opps_by_user)
		| set(quotation_counts)
		| set(order_counts)
		| set(order_amounts)
		| set(invoice_counts)
		| set(invoice_amounts)
		| set(payments_map)
	)
	if filters.get("sales_person"):
		active_users &= {filters.get("sales_person")}

	sales_persons = get_users(active_users)
	all_opps = [opp for opps in opps_by_user.values() for opp in opps]
	opp_quotations_map, opp_orders_map = get_opportunity_conversion_maps(all_opps)

	data = []
	for person in sales_persons:
		user = person.user_id
		user_name = person.user_name or user

		opps = opps_by_user.get(user, [])
		total_opportunities = len(opps)
		opp_quotations = sum(opp_quotations_map.get(opp, 0) for opp in opps)
		opp_sales_orders = sum(1 for opp in opps if opp in opp_orders_map)

		data.append(
			{
				"sales_person": user_name,
				"user_id": user,
				"total_opportunities": total_opportunities,
				"total_quotations": quotation_counts.get(user, 0),
				"total_sales_orders": order_counts.get(user, 0),
				"total_sales_order_amount": order_amounts.get(user, 0.0),
				"opp_sales_orders": opp_sales_orders,
				"total_sales_invoices": invoice_counts.get(user, 0),
				"total_sales_invoice_amount": invoice_amounts.get(user, 0.0),
				"total_invoice_payments": payments_map.get(user, 0.0),
				"opp_to_quotation_perc": (opp_quotations / total_opportunities * 100)
				if total_opportunities > 0
				else 0,
				"opp_to_so_percent": (opp_sales_orders / total_opportunities * 100)
				if total_opportunities > 0
				else 0,
			}
		)

	return data


def validate_branch_company(filters):
	if filters.get("company") and filters.get("branch"):
		branch_company = frappe.db.get_value("Branch", filters.get("branch"), "custom_cen_default_company")
		if branch_company != filters.get("company"):
			frappe.throw(
				_("Branch {0} does not belong to company {1}").format(
					filters.get("branch"), filters.get("company")
				)
			)


def get_branch_users(branch):
	if not branch:
		return set()
	return set(frappe.get_all("Branch User", filters={"parent": branch}, pluck="user"))


def in_branch(record_branch, user, branch, branch_users):
	# Records made before branches were rolled out have none; they belong to their user's branch
	return record_branch == branch or (not record_branch and user in branch_users)


def get_viewer_permissions():
	"""Allowed Companies and Branches from the current user's User Permissions."""
	permissions = frappe.permissions.get_user_permissions(frappe.session.user)
	return {
		doctype: {p.get("doc") for p in permissions.get(doctype, []) if p.get("doc")}
		for doctype in ("Company", "Branch")
	}


def is_permitted(company, branch, allowed):
	"""Whether the viewer's Company and Branch User Permissions allow a record."""
	for doctype, value in (("Company", company), ("Branch", branch)):
		allowed_values = allowed.get(doctype)
		if allowed_values and value and value not in allowed_values:
			return False
	return True


def matches_scope(row, filters, branch_users, allowed):
	user = row.user_id
	if not user or user in EXCLUDED_USERS:
		return False
	if not is_permitted(row.company, row.branch, allowed):
		return False
	if filters.get("sales_person") and user != filters.get("sales_person"):
		return False
	branch = filters.get("branch")
	if branch and not in_branch(row.branch, user, branch, branch_users):
		return False
	return True


def get_opportunities_by_user(filters, branch_users, allowed):
	"""Period Opportunities assigned to each CRM user, filtered by Company, Branch and permissions."""
	query_filters = {
		"creation": ["between", [filters.get("from_date"), filters.get("to_date")]],
		"custom_assigned_to": ["is", "set"],
	}
	if filters.get("company"):
		query_filters["company"] = filters.get("company")
	if filters.get("sales_person"):
		query_filters["custom_assigned_to"] = filters.get("sales_person")

	opportunities = frappe.get_all(
		"Opportunity",
		filters=query_filters,
		fields=["name", "custom_assigned_to as user_id", "company", "custom_cen_branch as branch"],
	)
	grouped = defaultdict(list)
	for opp in opportunities:
		if matches_scope(opp, filters, branch_users, allowed):
			grouped[opp.user_id].append(opp.name)
	return grouped


def get_quotation_counts(filters, branch_users, allowed):
	"""Submitted CRM Quotations in the period, credited to Opportunity.custom_assigned_to."""
	company_condition = "AND qt.company = %(company)s" if filters.get("company") else ""
	rows = frappe.db.sql(
		f"""
		SELECT
			opp.custom_assigned_to AS user_id,
			qt.company,
			qt.custom_cen_branch AS branch
		FROM `tabQuotation` qt
		JOIN `tabOpportunity` opp ON opp.name = qt.opportunity
		WHERE qt.docstatus = 1
			AND qt.transaction_date BETWEEN %(from_date)s AND %(to_date)s
			AND IFNULL(opp.custom_assigned_to, '') != ''
			{company_condition}
	""",
		filters,
		as_dict=True,
	)

	counts = Counter()
	for row in rows:
		if matches_scope(row, filters, branch_users, allowed):
			counts[row.user_id] += 1
	return counts


def get_order_totals(filters, branch_users, allowed):
	"""Submitted CRM Sales Orders in the period, credited to Opportunity.custom_assigned_to.

	Returns (counts_by_user, amounts_by_user)."""
	company_condition = "AND so.company = %(company)s" if filters.get("company") else ""
	rows = frappe.db.sql(
		f"""
		SELECT
			opp.custom_assigned_to AS user_id,
			so.company,
			so.branch,
			{sql_payable_amount("so")} AS amount
		FROM `tabSales Order` so
		JOIN ({CRM_ORDER_LINK_SQL}) link ON link.order_name = so.name
		JOIN `tabOpportunity` opp ON opp.name = link.opportunity
		WHERE so.docstatus = 1
			AND so.transaction_date BETWEEN %(from_date)s AND %(to_date)s
			AND IFNULL(opp.custom_assigned_to, '') != ''
			{company_condition}
	""",
		filters,
		as_dict=True,
	)

	counts = Counter()
	amounts = defaultdict(float)
	for row in rows:
		if not matches_scope(row, filters, branch_users, allowed):
			continue
		counts[row.user_id] += 1
		amounts[row.user_id] += flt(row.amount)
	return counts, amounts


def get_invoice_totals(filters, branch_users, allowed):
	"""Submitted CRM Sales Invoices in the period, credited to Opportunity.custom_assigned_to.

	Returns (counts_by_user, amounts_by_user). Credit notes (is_return = 1) reduce the amount
	without inflating the invoice count."""
	company_condition = "AND si.company = %(company)s" if filters.get("company") else ""
	rows = frappe.db.sql(
		f"""
		SELECT
			opp.custom_assigned_to AS user_id,
			si.company,
			COALESCE(NULLIF(si.branch, ''), so.branch) AS branch,
			si.is_return,
			{sql_payable_amount("si")} AS amount
		FROM `tabSales Invoice` si
		JOIN ({CRM_INVOICE_LINK_SQL}) link ON link.invoice_name = si.name
		JOIN `tabSales Order` so ON so.name = link.sales_order
		JOIN `tabOpportunity` opp ON opp.name = link.opportunity
		WHERE si.docstatus = 1
			AND si.posting_date BETWEEN %(from_date)s AND %(to_date)s
			AND IFNULL(opp.custom_assigned_to, '') != ''
			{company_condition}
	""",
		filters,
		as_dict=True,
	)

	counts = Counter()
	amounts = defaultdict(float)
	for row in rows:
		if not matches_scope(row, filters, branch_users, allowed):
			continue
		if not row.is_return:
			counts[row.user_id] += 1
		amounts[row.user_id] += flt(row.amount)
	return counts, amounts


def get_payments(filters, branch_users, allowed):
	"""Payments received in the period against CRM Sales Invoices (less refunds), credited to Opportunity.custom_assigned_to."""
	company_condition = "AND pe.company = %(company)s" if filters.get("company") else ""
	rows = frappe.db.sql(
		f"""
		SELECT
			opp.custom_assigned_to AS user_id,
			si.company,
			COALESCE(NULLIF(si.branch, ''), so.branch) AS branch,
			IF(pe.payment_type = 'Pay', -ABS(per.allocated_amount), per.allocated_amount) AS amount
		FROM `tabPayment Entry` pe
		JOIN `tabPayment Entry Reference` per ON per.parent = pe.name
		JOIN `tabSales Invoice` si ON si.name = per.reference_name
		JOIN ({CRM_INVOICE_LINK_SQL}) link ON link.invoice_name = si.name
		JOIN `tabSales Order` so ON so.name = link.sales_order
		JOIN `tabOpportunity` opp ON opp.name = link.opportunity
		WHERE pe.docstatus = 1
			AND pe.party_type = 'Customer'
			AND pe.posting_date BETWEEN %(from_date)s AND %(to_date)s
			AND per.reference_doctype = 'Sales Invoice'
			AND si.docstatus = 1
			AND IFNULL(opp.custom_assigned_to, '') != ''
			{company_condition}
	""",
		filters,
		as_dict=True,
	)

	totals = defaultdict(float)
	for row in rows:
		if matches_scope(row, filters, branch_users, allowed):
			totals[row.user_id] += flt(row.amount)
	return totals


def chunks(values, size=2000):
	values = list(values)
	for start in range(0, len(values), size):
		yield values[start : start + size]


def get_opportunity_conversion_maps(opp_names):
	"""{opportunity: quotation_count} and set of opportunities that reached a submitted Sales Order."""
	if not opp_names:
		return {}, set()

	quotations = []
	for names in chunks(set(opp_names)):
		quotations.extend(
			frappe.get_all(
				"Quotation",
				filters={"opportunity": ["in", names], "docstatus": 1},
				fields=["name", "opportunity"],
			)
		)
	if not quotations:
		return {}, set()

	opp_quotations = Counter(q.opportunity for q in quotations)
	quote_to_opp = {q.name: q.opportunity for q in quotations}
	converted_opps = set()
	for names in chunks(quote_to_opp):
		for (qt_name,) in frappe.db.sql(
			"""
			SELECT DISTINCT prevdoc_docname
			FROM `tabSales Order Item`
			WHERE prevdoc_docname IN %s
				AND docstatus = 1
		""",
			(names,),
		):
			opp = quote_to_opp.get(qt_name)
			if opp:
				converted_opps.add(opp)

	return opp_quotations, converted_opps


def get_users(users):
	if not users:
		return []
	return frappe.get_all(
		"User",
		filters={"name": ["in", list(users)]},
		fields=["name as user_id", "full_name as user_name"],
		order_by="full_name asc",
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_sales_users(doctype, txt, searchfield, start, page_len, filters):
	filters = frappe.parse_json(filters) if filters else {}
	company = filters.get("company")
	branch = filters.get("branch")
	allowed = get_viewer_permissions()

	if branch or company or allowed.get("Branch") or allowed.get("Company"):
		conditions = [
			"u.enabled = 1",
			"u.name NOT IN ('Administrator', 'Guest')",
			"(u.name LIKE %(txt)s OR u.full_name LIKE %(txt)s)",
		]
		params = {"txt": f"%%{txt}%%", "start": start, "page_len": page_len}
		if branch:
			conditions.append("bu.parent = %(branch)s")
			params["branch"] = branch
		elif company:
			conditions.append("b.custom_cen_default_company = %(company)s")
			params["company"] = company
		if allowed.get("Branch"):
			conditions.append("bu.parent IN %(allowed_branches)s")
			params["allowed_branches"] = tuple(allowed["Branch"])
		if allowed.get("Company"):
			conditions.append("b.custom_cen_default_company IN %(allowed_companies)s")
			params["allowed_companies"] = tuple(allowed["Company"])

		where_clause = " AND ".join(conditions)
		return frappe.db.sql(
			f"""
			SELECT DISTINCT u.name, u.full_name
			FROM `tabUser` u
			JOIN `tabBranch User` bu ON bu.user = u.name
			JOIN `tabBranch` b ON b.name = bu.parent
			WHERE {where_clause}
			ORDER BY u.full_name ASC
			LIMIT %(start)s, %(page_len)s
		""",
			params,
		)

	return frappe.db.sql(
		"""
		SELECT DISTINCT u.name, u.full_name
		FROM `tabUser` u
		JOIN `tabHas Role` hr ON u.name = hr.parent AND hr.parenttype = 'User'
		WHERE hr.role IN ('Sales Person', 'CRM Admin')
			AND u.enabled = 1
			AND u.name NOT IN ('Administrator', 'Guest')
			AND (u.name LIKE %(txt)s OR u.full_name LIKE %(txt)s)
		ORDER BY u.full_name ASC
		LIMIT %(start)s, %(page_len)s
	""",
		{
			"txt": f"%%{txt}%%",
			"start": start,
			"page_len": page_len,
		},
	)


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
					"values": [d.get("total_opportunities") for d in data],
				},
				{
					"name": _("Total Quotations"),
					"values": [d.get("total_quotations") for d in data],
				},
				{
					"name": _("Total Sales Invoices"),
					"values": [d.get("total_sales_invoices") for d in data],
				},
			],
		},
		"type": "bar",
		"colors": ["#743ee2", "#ff5858", "#2490ef"],
	}


def get_report_summary(data):
	if not data:
		return []

	total_opps = sum(d.get("total_opportunities", 0) for d in data)
	total_quotations = sum(d.get("total_quotations", 0) for d in data)
	total_order_amount = sum(d.get("total_sales_order_amount", 0) for d in data)
	total_invoices = sum(d.get("total_sales_invoices", 0) for d in data)
	total_invoice_amount = sum(d.get("total_sales_invoice_amount", 0) for d in data)
	total_payments = sum(d.get("total_invoice_payments", 0) for d in data)
	total_company_sos = sum(d.get("opp_sales_orders", 0) for d in data)
	company_yield = (total_company_sos / total_opps * 100) if total_opps > 0 else 0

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
			"value": total_invoices,
			"indicator": "Orange",
			"label": _("Total Sales Invoices"),
			"datatype": "Int",
		},
		{
			"value": company_yield,
			"indicator": "Blue",
			"label": _("Opportunity to Sales Order %"),
			"datatype": "Percent",
		},
		{
			"value": total_order_amount,
			"indicator": "Blue",
			"label": _("Total Sales Order Value"),
			"datatype": "Currency",
		},
		{
			"value": total_invoice_amount,
			"indicator": "Blue",
			"label": _("Total Invoice Amount"),
			"datatype": "Currency",
		},
		{
			"value": total_payments,
			"indicator": "Green",
			"label": _("Total Company Revenue"),
			"datatype": "Currency",
		},
	]
