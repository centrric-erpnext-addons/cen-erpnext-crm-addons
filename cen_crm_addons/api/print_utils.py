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


def label_font_src():
	"""The label font, for use in @font-face url(). It is carried inside the page so a label is the same size on any
	server or computer: without Arial the server picks a wider font and lines wrap. It is a cut-down Liberation
	Sans Bold (same letter widths as Arial), see public/fonts/label_sans_OFL.txt."""
	with open(frappe.get_app_path("cen_crm_addons", "public", "fonts", "label_sans_bold.ttf"), "rb") as font:
		return "data:font/ttf;base64," + b64encode(font.read()).decode()
