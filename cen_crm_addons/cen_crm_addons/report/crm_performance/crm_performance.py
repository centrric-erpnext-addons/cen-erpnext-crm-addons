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

	# Quotations, Sales Orders and payments go to whoever made them; see credited_user for the exception
	back_office = get_back_office_users()
	quotation_counts = get_document_counts("Quotation", "custom_cen_branch", filters, branch_users, back_office)
	order_counts = get_document_counts("Sales Order", "branch", filters, branch_users, back_office)
	payments_map = get_payments(filters, branch_users, back_office)

	sales_persons = get_sales_persons(
		filters, opportunity_filters, branch_users,
		extra_users=set(quotation_counts) | set(order_counts) | set(payments_map),
	)

	for person in sales_persons:
		user = person.user_id
		user_name = person.user_name or user

		# 1. Total Opportunities (Restoring get_all for stability)
		opps = get_user_opportunities(user, filters, opportunity_filters, branch_users)
		total_opportunities = len(opps)

		# 2. Quotations, Sales Orders and Payments credited to this user in the period
		total_quotations = quotation_counts.get(user, 0)
		total_sales_orders = order_counts.get(user, 0)
		total_invoice_payments = payments_map.get(user, 0)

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
			"total_invoice_payments": total_invoice_payments,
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

BACK_OFFICE_OWN_SHARE = 0.25

def get_back_office_users():
	"""Logins that make quotations and orders for the sales persons, not for their own opportunities.

	A login is back office when fewer than a quarter of the quotations and orders it has ever made are
	on opportunities assigned to itself. Logins with no quotations or orders at all are not."""
	rows = frappe.db.sql("""
		SELECT
			doc.owner,
			SUM(opp.custom_assigned_to = doc.owner) AS own,
			SUM(opp.custom_assigned_to != doc.owner) AS other
		FROM (
			SELECT qt.owner, qt.opportunity
			FROM `tabQuotation` qt
			WHERE qt.docstatus < 2 AND IFNULL(qt.opportunity, '') != ''
			UNION ALL
			SELECT so.owner, MIN(qt.opportunity)
			FROM `tabSales Order` so
			JOIN `tabSales Order Item` soi ON soi.parent = so.name
			JOIN `tabQuotation` qt ON qt.name = soi.prevdoc_docname
			WHERE so.docstatus < 2
			GROUP BY so.name, so.owner
		) doc
		JOIN `tabOpportunity` opp ON opp.name = doc.opportunity
		WHERE IFNULL(opp.custom_assigned_to, '') != ''
		GROUP BY doc.owner
	""")
	return {owner for owner, own, other in rows if (own or 0) < BACK_OFFICE_OWN_SHARE * ((own or 0) + (other or 0))}

def credited_user(owner, assigned_to, back_office):
	"""The user a quotation, order or payment is credited to.

	Whoever made it, unless that login is back office (it makes them for the sales persons). Those go to
	the sales person the opportunity is assigned to."""
	if owner in back_office and assigned_to:
		return assigned_to
	return owner

def is_permitted(company, branch):
	"""Whether the logged in user's Company and Branch permissions allow a record of this company and branch.

	Quotations and Sales Orders get this from get_list. Opportunities and payments are read without it,
	so they are checked here to keep every column on the same records."""
	permissions = frappe.permissions.get_user_permissions(frappe.session.user)
	for doctype, value in (("Company", company), ("Branch", branch)):
		allowed = {p.get("doc") for p in permissions.get(doctype, [])}
		if allowed and value and value not in allowed:
			return False
	return True

def chunks(values, size=2000):
	values = list(values)
	for start in range(0, len(values), size):
		yield values[start:start + size]

def get_assigned_to_for_quotations(quotation_opportunities):
	"""{opportunity: assigned user} for the given opportunity names."""
	assigned = {}
	for names in chunks({o for o in quotation_opportunities if o}):
		for row in frappe.get_all(
			"Opportunity", filters={"name": ["in", names]}, fields=["name", "custom_assigned_to"]
		):
			assigned[row.name] = row.custom_assigned_to
	return assigned

def get_assigned_to_for_orders(order_names):
	"""{Sales Order: user the opportunity it came from is assigned to}."""
	order_opportunity = {}
	for names in chunks(set(order_names)):
		for order, opportunity in frappe.db.sql("""
			SELECT soi.parent, MIN(qt.opportunity)
			FROM `tabSales Order Item` soi
			JOIN `tabQuotation` qt ON qt.name = soi.prevdoc_docname
			WHERE soi.parent IN %s
			GROUP BY soi.parent
		""", (names,)):
			order_opportunity[order] = opportunity
	assigned = get_assigned_to_for_quotations(order_opportunity.values())
	return {order: assigned.get(opportunity) for order, opportunity in order_opportunity.items()}

def get_document_counts(doctype, branch_field, filters, branch_users, back_office):
	"""Submitted documents credited to each user, by their date. Drafts and cancelled ones are left out."""
	query_filters = [
		["transaction_date", "between", [filters.get("from_date"), filters.get("to_date")]],
		["docstatus", "=", 1],
	]
	if filters.get("company"):
		query_filters.append(["company", "=", filters.get("company")])
	fields = ["name", "owner", branch_field] + (["opportunity"] if doctype == "Quotation" else [])
	documents = frappe.get_list(doctype, filters=query_filters, fields=fields, limit_page_length=0)

	# Only documents made by a back-office login can be credited to someone else
	made_by_back_office = [d for d in documents if d.owner in back_office]
	if doctype == "Quotation":
		assigned_to = get_assigned_to_for_quotations(d.opportunity for d in made_by_back_office)
		assigned_to = {d.name: assigned_to.get(d.opportunity) for d in made_by_back_office}
	else:
		assigned_to = get_assigned_to_for_orders(d.name for d in made_by_back_office)

	branch = filters.get("branch")
	counts = Counter()
	for d in documents:
		user = credited_user(d.owner, assigned_to.get(d.name), back_office)
		if filters.get("sales_person") and user != filters.get("sales_person"):
			continue
		if branch and not in_branch(d.get(branch_field), user, branch, branch_users):
			continue
		counts[user] += 1
	return counts

def get_payments(filters, branch_users, back_office):
	"""Money received against Sales Invoices in the period, less refunds, per user.

	Each invoice goes to the user who made the order it was billed from."""
	company_condition = "AND pe.company = %(company)s" if filters.get("company") else ""
	# An invoice payment goes back to the order it was billed from; an invoice without one, to its own creator
	payments = frappe.db.sql(f"""
		SELECT
			payment.amount,
			payment.sales_order,
			COALESCE(so.owner, si.owner) AS user_id,
			COALESCE(so.branch, si.branch) AS branch,
			si.company
		FROM (
			SELECT
				IF(pe.payment_type = 'Pay', -ABS(per.allocated_amount), per.allocated_amount) AS amount,
				per.reference_name,
				(
					SELECT MIN(sii.sales_order) FROM `tabSales Invoice Item` sii
					WHERE sii.parent = per.reference_name
				) AS sales_order
			FROM
				`tabPayment Entry` pe
			JOIN
				`tabPayment Entry Reference` per ON pe.name = per.parent
			WHERE
				pe.docstatus = 1
				AND pe.party_type = 'Customer'
				AND pe.posting_date BETWEEN %(from_date)s AND %(to_date)s
				AND per.reference_doctype = 'Sales Invoice'
				{company_condition}
		) payment
		LEFT JOIN
			`tabSales Order` so ON so.name = payment.sales_order
		JOIN
			`tabSales Invoice` si ON si.name = payment.reference_name
		WHERE
			si.docstatus = 1
	""", filters, as_dict=True)

	assigned_to = get_assigned_to_for_orders(
		p.sales_order for p in payments if p.sales_order and p.user_id in back_office
	)

	branch = filters.get("branch")
	totals = {}
	for p in payments:
		if not is_permitted(p.company, p.branch):
			continue
		user = credited_user(p.user_id, assigned_to.get(p.sales_order), back_office)
		if filters.get("sales_person") and user != filters.get("sales_person"):
			continue
		if branch and not in_branch(p.branch, user, branch, branch_users):
			continue
		totals[user] = totals.get(user, 0) + p.amount
	return totals

def get_opportunity_conversion(opps):
	"""Number of quotations and Sales Orders that came out of these opportunities."""
	if not opps:
		return 0, 0
	quotations = frappe.db.get_list("Quotation", filters={
		"opportunity": ["in", [o.name for o in opps]],
		"docstatus": 1
	})
	if not quotations:
		return 0, 0
	sales_orders = frappe.db.sql("""
		SELECT COUNT(DISTINCT parent)
		FROM `tabSales Order Item`
		WHERE prevdoc_docname IN %s
		AND docstatus = 1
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
	opportunities = frappe.get_all(
		"Opportunity", filters=query_filters, or_filters=or_filters, fields=["name", "company", "custom_cen_branch"]
	)
	return [o for o in opportunities if is_permitted(o.company, o.custom_cen_branch)]

def get_sales_persons(filters, opportunity_filters, branch_users, extra_users):
	"""Users with opportunities in the period plus extra_users. Without a company or branch, lead assignees too."""
	opps = frappe.get_all(
		"Opportunity",
		filters={
			"creation": ["between", [filters.get("from_date"), filters.get("to_date")]],
			"custom_assigned_to": ["is", "set"],
			**opportunity_filters,
		},
		fields=["custom_assigned_to", "custom_cen_branch", "company"],
	)
	opps = [o for o in opps if is_permitted(o.company, o.custom_cen_branch)]
	branch = filters.get("branch")
	if branch:
		opps = [o for o in opps if in_branch(o.custom_cen_branch, o.custom_assigned_to, branch, branch_users)]
	users = {o.custom_assigned_to for o in opps} | set(extra_users)
	if not (filters.get("company") or branch):
		users |= set(frappe.get_list(
			"Lead", filters={"custom_assigned_to": ["is", "set"]}, pluck="custom_assigned_to", limit_page_length=0
		))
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
	total_payments = sum([d.get("total_invoice_payments") for d in data])
	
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
