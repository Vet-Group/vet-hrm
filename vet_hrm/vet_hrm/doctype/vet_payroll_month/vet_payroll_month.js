// One button per step of the payroll run: the buttons shown are the ones the month's status allows.
const RUN = "vet_hrm.payroll.run.";

const STEPS = {
	Draft: [["Lock workdays", "lock_workdays"]],
	"Công locked": [["Prepare inputs", "prepare_inputs"]],
	"Inputs ready": [
		["Prepare inputs", "prepare_inputs"],
		["Draft slips", "draft_slips"],
	],
	"Slips drafted": [["Publish", "publish"]],
	Published: [["Confirm", "confirm"]],
	Confirmed: [["Submit slips", "submit_slips"]],
	Paid: [["Close", "close"]],
};

function call(frm, method, args) {
	frappe.call({
		method: RUN + method,
		args: { month: frm.doc.name, ...args },
		freeze: true,
		callback: () => frm.reload_doc(),
	});
}

frappe.ui.form.on("VET Payroll Month", {
	refresh(frm) {
		if (frm.is_new()) return;
		for (const [label, method] of STEPS[frm.doc.status] || []) {
			frm.add_custom_button(__(label), () => call(frm, method), __("Run"));
		}
		if (["Slips drafted", "Published", "Confirmed"].includes(frm.doc.status)) {
			frm.add_custom_button(
				__("Back to inputs"),
				() =>
					frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }, (values) =>
						call(frm, "back_to_inputs", { reason: values.reason })
					),
				__("Run")
			);
		}
		const screen = () => window.open(`/workspace/hr/payroll?month=${encodeURIComponent(frm.doc.name)}`);
		// The screen names who was not transferred before the month is marked.
		if (frm.doc.status === "Confirmed") frm.add_custom_button(__("Mark paid"), screen, __("Run"));
		if (["Confirmed", "Paid"].includes(frm.doc.status)) {
			// The screen that checks the file before it is downloaded.
			frm.add_custom_button(__("Bank transfer file"), screen, __("Run"));
		}
		// Pay still to be paid after the month was closed, withheld pay for one.
		if (frm.doc.status === "Closed") frm.add_custom_button(__("Pay still to be paid"), screen, __("Run"));
	},
});
