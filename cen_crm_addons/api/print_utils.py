# Helpers for print formats (registered as Jinja methods in hooks.py).

from base64 import b64encode
from io import BytesIO

import frappe
import pyqrcode


def qr_code_src(data):
	"""`data` as a QR code image, for use in <img src="...">. Made on the server, so printing does not depend on
	an outside QR website."""
	stream = BytesIO()
	pyqrcode.create(str(data), error="M").svg(stream, scale=8, quiet_zone=1, background="#fff")
	return "data:image/svg+xml;base64," + b64encode(stream.getvalue()).decode()


def print_page_size():
	"""The paper size of the PDF being made ("A4", "A5" ...), or None when there is none to go by: the on-screen
	print view, or a Custom size. Frappe does not hand the size to the print format, so it is read from where the
	PDF was asked for."""
	job = getattr(frappe.local, "job", None)
	if job and job.kwargs.get("options"):  # list view Print with Background Print
		options = job.kwargs["options"]
	else:
		options = frappe.form_dict.get("options")  # list view Print
	if options:
		return (frappe.parse_json(options) or {}).get("page-size")
	if (frappe.form_dict.get("cmd") or "").endswith(".download_pdf"):  # PDF button on one document
		return frappe.db.get_single_value("Print Settings", "pdf_page_size") or "A4"
	return None
