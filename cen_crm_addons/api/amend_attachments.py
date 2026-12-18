import frappe


class AmendKeepsAttachmentsMixin:
	"""Amending a cancelled document copies its attachments to the new one.

	Frappe reads every attached file from disk to make that copy, so the amend stops with a
	"file not found" error when a picture is missing (for example on a site copied without its
	uploaded files). The attachment is then kept as a record pointing at the same file instead, as
	it is on the cancelled document. When the file is there, the normal copy is made, as before.
	"""

	def copy_attachments_from_amended_from(self):
		from frappe.desk.form.load import get_attachments

		for attach_item in get_attachments(self.doctype, self.amended_from):
			file_values = {
				"doctype": "File",
				"file_url": attach_item.file_url,
				"file_name": attach_item.file_name,
				"attached_to_name": self.name,
				"attached_to_doctype": self.doctype,
				"folder": "Home/Attachments",
				"is_private": attach_item.is_private,
			}
			try:
				frappe.get_doc(file_values).save()
			except OSError:
				# FileNotFoundError, or Frappe's own "File ... does not exist" check
				attachment = frappe.get_doc(file_values)
				attachment.flags.copy_from_existing_file = True  # do not read the file
				attachment.flags.ignore_validate = True  # do not check the file is on disk
				attachment.save()
