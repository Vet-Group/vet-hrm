import frappe
from frappe import _

from vet_hrm import checkin

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = f"/login?redirect-to={checkin.CONSENT_PAGE}"
		raise frappe.Redirect
	notice = checkin.consent_notice()
	context.title = _("Đồng ý thông báo vị trí chấm công")
	context.no_breadcrumbs = 1
	context.employee = checkin.own_employee()
	context.notice = notice["text"]
	context.version = notice["version"]
	context.given = notice["given"]
	context.csrf_token = frappe.sessions.get_csrf_token()
