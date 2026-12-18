"""Pure rules of the requests: the request types of the Base catalogue (table 37.2), the Leave Types, the approval
chains and the statuses. No frappe here, so the rules are tested without a site; `leave_types` writes the masters and
`approval` walks the chains.

Labels are the Base's own (Vietnamese) so a carried Lark request finds its type by label. No amount anywhere.
"""

# Statuses of `VET HR Request` and `VET Salary Advance`.
DRAFT, PENDING, APPROVED, REJECTED, CANCELLED = "Draft", "Pending", "Approved", "Rejected", "Cancelled"
OPEN = (DRAFT, PENDING)

# Steps of an approval chain (37.2 `Luồng phê duyệt`): the direct manager, HR, the CEO.
QLTT, HCNS, CEO = "Quản lý trực tiếp", "HCNS", "CEO"
ARROW = " → "
CHAINS = (QLTT, f"{QLTT}{ARROW}{HCNS}", f"{QLTT}{ARROW}{HCNS}{ARROW}{CEO}", f"{HCNS}{ARROW}{CEO}")

HR_ROLES = ("HR Manager", "HR User")
# The board (BOD): approves the CEO step and salary advances, reads pay. Created and granted by the access walls.
VIEWER = "VET HR Viewer"

# Sessions of a request (37 `4M_Ca làm việc`).
MORNING, AFTERNOON, FULL_DAY = "Sáng", "Chiều", "Cả ngày"

GROUP_1 = "I. VẮNG MẶT & SẮP XẾP CÔNG VIỆC ĐẶC THÙ"
GROUP_2 = "II. NGHỈ HƯỞNG LƯƠNG DO NSDLĐ CHI TRẢ"
GROUP_3 = "III. NGHỈ HƯỞNG TRỢ CẤP TỪ QUỸ BẢO HIỂM XÃ HỘI (BHXH)"
GROUP_4 = "IV. NGHỈ KHÔNG HƯỞNG LƯƠNG & TẠM NGƯNG CÔNG VIỆC"
GROUP_5 = "V. LIÊN QUAN ĐẾN THỜI GIAN LÀM VIỆC"

HR_REQUEST, LEAVE_APPLICATION = "VET HR Request", "Leave Application"

# Leave Types of hrms: name -> flags. Annual leave and paid personal leave may go negative like the Base; the social
# insurance and unpaid types are leave without pay for the company.
ANNUAL_LEAVE = "Phép năm"
PAID_PERSONAL = "Việc riêng có lương"
SICK, CHILD_SICK, MATERNITY, UNPAID, SUSPENSION = "Ốm đau", "Con ốm", "Thai sản", "Không lương", "Tạm hoãn HĐ"
LEAVE_TYPES = {
	ANNUAL_LEAVE: {"allow_negative": 1, "is_carry_forward": 1},
	PAID_PERSONAL: {"allow_negative": 1},
	SICK: {"is_lwp": 1},
	CHILD_SICK: {"is_lwp": 1},
	MATERNITY: {"is_lwp": 1},
	UNPAID: {"is_lwp": 1},
	SUSPENSION: {"is_lwp": 1},
}


def _type(label, group, chain, target=HR_REQUEST, **flags):
	return {
		"request_type": label,
		"request_group": group,
		"approval_chain": chain,
		"target_doctype": target,
		"counts_as_workday": 0,
		"may_use_annual_leave": 0,
		"voids_punch": 0,
		"is_health": 0,
		"is_overtime": 0,
		"cong_per_shift": None,
		"leave_type": None,
		**flags,
	}


_QH, _QHC, _HC = CHAINS[1], CHAINS[2], CHAINS[3]
_LEAVE = {"target": LEAVE_APPLICATION, "voids_punch": 1}

# The catalogue 37.2 (labels, group, chain, counts as workday, may use annual leave) plus what ERP needs: the DocType a
# request of the type is filed on, its Leave Type, whether it voids the punches it covers, whether it is health data
# (type and dates only: no reason at level 0) and the công of one session when it is not the schedule's. Types the
# Base never used (Nghỉ Lễ Tết: holidays come from the Holiday List; Nghỉ Hằng năm: annual leave is a flag) are left
# out. A carried Lark request of a leave type is filed on VET HR Request: the Base already deducted its leave.
# Frappe refuses "<" and ">" in a name: the Base's label of the long leave is kept in `LARK_LABELS` for the carry-over.
OVER_3_DAYS = "Nghỉ phép (trên 3 ngày)"
LARK_LABELS = {"Nghỉ phép (> 3 ngày)": OVER_3_DAYS}

REQUEST_TYPES = (
	_type("Tăng ca", GROUP_5, QLTT, is_overtime=1),
	_type("Giải trình công", GROUP_5, _QH, counts_as_workday=1, voids_punch=1),
	_type("Đi trễ", GROUP_5, QLTT, may_use_annual_leave=1),
	_type("Về sớm", GROUP_5, QLTT, may_use_annual_leave=1),
	_type("Làm việc từ xa / tại nhà", GROUP_1, _QH, counts_as_workday=1, voids_punch=1),
	_type("Nghỉ đi công tác", GROUP_1, _QH, counts_as_workday=1, voids_punch=1),
	_type("Ra ngoài trong giờ làm việc", GROUP_1, QLTT, counts_as_workday=1, cong_per_shift=0.5),
	_type("Nghỉ do cử đi học/đào tạo", GROUP_1, _QH, counts_as_workday=1, voids_punch=1),
	_type("Nghỉ khám sức khoẻ định kỳ", GROUP_1, _QH, counts_as_workday=1, voids_punch=1, is_health=1),
	_type("Làm việc theo phân công của cấp trên", GROUP_1, QLTT, counts_as_workday=1, cong_per_shift=0.5),
	_type("Nghỉ việc", GROUP_4, _QHC),
	_type(
		"Nghỉ phép nửa ngày (0.5 ngày)",
		GROUP_4,
		QLTT,
		may_use_annual_leave=1,
		leave_type=ANNUAL_LEAVE,
		**_LEAVE,
	),
	_type("Nghỉ phép (≤ 3 ngày)", GROUP_4, QLTT, may_use_annual_leave=1, leave_type=ANNUAL_LEAVE, **_LEAVE),
	_type(OVER_3_DAYS, GROUP_4, _QHC, may_use_annual_leave=1, leave_type=ANNUAL_LEAVE, **_LEAVE),
	_type(
		"Nghỉ việc riêng có hưởng lương",
		GROUP_2,
		QLTT,
		counts_as_workday=1,
		leave_type=PAID_PERSONAL,
		**_LEAVE,
	),
	_type("Nghỉ việc riêng không hưởng lương", GROUP_4, QLTT, leave_type=UNPAID, **_LEAVE),
	_type("Nghỉ Ốm đau (Bản thân)", GROUP_3, _QH, is_health=1, leave_type=SICK, **_LEAVE),
	_type("Nghỉ Chăm sóc con ốm", GROUP_3, _QH, is_health=1, leave_type=CHILD_SICK, **_LEAVE),
	_type("Nghỉ Thai sản (Lao động nữ)", GROUP_3, _HC, is_health=1, leave_type=MATERNITY, **_LEAVE),
	_type("Nghỉ Thai sản (Lao động nam)", GROUP_3, _HC, is_health=1, leave_type=MATERNITY, **_LEAVE),
	_type("Tạm hoãn Hợp đồng lao động", GROUP_4, _HC, leave_type=SUSPENSION, **_LEAVE),
)


def steps(chain: str) -> tuple[str, ...]:
	"""The steps of a chain, in order."""
	found = tuple(step.strip() for step in (chain or "").split(ARROW.strip()) if step.strip())
	if not found or any(step not in (QLTT, HCNS, CEO) for step in found):
		raise ValueError(f"unknown approval chain {chain!r}")
	return found
