// The approval actions (vet_hrm.requests.approval) as buttons: a fallback to the Workspace screens and HR's tool. The
// buttons shown are the ones the server's `vet_actions` (onload) allows; each action checks again.
// Wrapped: a form script's names must not clash with another one's on the same page.
(() => {
	const ACTIONS = "vet_hrm.requests.approval.";

	function act(frm, method, args) {
		frappe.call({
			method: ACTIONS + method,
			type: "POST",
			args: { doctype: frm.doctype, name: frm.doc.name, ...args },
			freeze: true,
			callback: () => frm.reload_doc(),
		});
	}

	frappe.ui.form.on("VET Salary Advance", {
		refresh(frm) {
			const can = (frm.doc.__onload && frm.doc.__onload.vet_actions) || {};
			if (frm.is_new() || frm.is_dirty()) return;
			if (can.send) frm.add_custom_button(__("Gửi"), () => act(frm, "send"));
			if (can.decide) {
				frm.add_custom_button(__("Duyệt"), () => act(frm, "approve"), __("Quyết định"));
				frm.add_custom_button(
					__("Từ chối"),
					() =>
						frappe.prompt(
							{ fieldname: "note", fieldtype: "Small Text", label: __("Lý do từ chối"), reqd: 1 },
							(values) => act(frm, "reject", { note: values.note }),
							__("Từ chối")
						),
					__("Quyết định")
				);
			}
			if (can.cancel) {
				frm.add_custom_button(__("Huỷ"), () => frappe.confirm(__("Huỷ đơn này?"), () => act(frm, "cancel")));
			}
		},
	});
})();
