"""Errors of vet_hrm. A message reaches the Error Log, Sentry, the browser and journald, so it names DocTypes, record
ids and field names only, never a value (an amount, a name, a number)."""

import frappe


class VetHrmError(frappe.ValidationError):
	"""An error whose message holds DocTypes, record ids and field names only."""


class PayrollCurrencyError(Exception):
	"""A Payroll Entry would post pay the HR app must not post. Not a ValidationError on purpose: hrms skips a slip that
	raises one and leaves a queued Payroll Entry "Queued" with no reason; any other error marks the entry "Failed"."""

	http_status_code = 417


def safe_error(error: BaseException, doctype: str | None = None, name: str | None = None) -> VetHrmError:
	"""`error` without its message, which can quote a value (a database error quotes the row): its class and the record
	it hit. A VetHrmError is safe as it is and often tells HR what to do, so it stays, without the
	frames it came through: their locals can hold pay. Raise it `from None`, so the original is not chained into the
	traceback."""
	if isinstance(error, VetHrmError):
		return error.with_traceback(None)
	where = " ".join(str(part) for part in (doctype, name) if part)
	return VetHrmError(f"{type(error).__name__} on {where}" if where else type(error).__name__)


def without_values(work, what: str, doctype: str, name: str):
	"""The answer of `work`, which reads pay. A refusal of ours or of a permission goes on, so its reader is told why. Any
	other failure is logged by its class, as one in `what` of `name`, and raised as `safe_error`."""
	try:
		return work()
	except (VetHrmError, frappe.PermissionError) as refusal:
		raise refusal.with_traceback(None) from None
	except Exception as error:
		failed, safe = type(error).__name__, safe_error(error, doctype, name)
	# After the `except`: the error tracker takes the error being handled, and its message and frames can hold pay.
	# Deferred: a read ends with a rollback.
	frappe.log_error(title=f"{failed} in {what} of {name}", message=failed, defer_insert=True)
	raise safe from None
