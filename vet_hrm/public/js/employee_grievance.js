// Frappe cannot save a complaint that names a payslip since deleted or cancelled: HR opening it drops the link.
frappe.ui.form.on("Employee Grievance", {
	refresh(frm) {
		const { associated_document_type: type, associated_document: slip, docstatus } = frm.doc;
		if (frm.is_new() || docstatus || type !== "Salary Slip" || !slip) return;
		if (!frappe.user.has_role(["HR Manager", "HR User"])) return;
		frappe.call({
			method: "vet_hrm.complaints.unlink_gone_slip",
			args: { grievance: frm.doc.name },
			callback: ({ message }) => {
				if (!message) return;
				frappe.msgprint(__("Phiếu lương của khiếu nại này đã bị xoá hoặc huỷ nên liên kết đã được gỡ. Ghi kết quả rồi lưu như bình thường."));
				frm.reload_doc();
			},
		});
	},
});
