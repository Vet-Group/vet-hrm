"""The working schedule (Base table 1.8) and the score matrix (Base table 1.9) as the Lark Base HRM held them on
2026-12-18: company rules, no personal data. They seed `VET HR Settings`; HR edits them there afterwards.
"""

from dataclasses import replace
from datetime import date

from vet_hrm.attendance.engine import AFTERNOON, FULL_DAY, IN, MORNING, OUT, ScheduleRule, ScoreRule

V1, V2 = date(2025, 1, 1), date(2026, 11, 1)

# V1: Monday to Saturday 07:30-11:00 and 13:00-16:30, every day 1 công. V2: the morning ends 11:30, a Saturday is a
# morning only (every Saturday punch belongs to the morning, the afternoon factor is 0). The morning early-leave edge
# is 09:30 since 2026-11-25.
SCHEDULE = (
	ScheduleRule(V1, MORNING, IN, on_time=7.5167, grace=8.0166, work_start=7.5),
	ScheduleRule(
		V1, MORNING, OUT, on_time=11.0, grace=9.5, out_max=12.5, saturday_out_max=12.5, work_end=11.0
	),
	ScheduleRule(V1, AFTERNOON, IN, on_time=13.0167, grace=13.5166, work_start=13.0),
	ScheduleRule(V1, AFTERNOON, OUT, on_time=16.4999, grace=15.0, out_max=23.9, work_end=16.5),
	ScheduleRule(V1, FULL_DAY, session_cong=1.0),
	ScheduleRule(V2, MORNING, IN, on_time=7.5167, grace=8.0166, work_start=7.5),
	ScheduleRule(
		V2, MORNING, OUT, on_time=11.4999, grace=10.0, out_max=12.5, saturday_out_max=23.9, work_end=11.5
	),
	ScheduleRule(V2, AFTERNOON, IN, on_time=13.0167, grace=13.5166, saturday_factor=0.0, work_start=13.0),
	ScheduleRule(
		V2, AFTERNOON, OUT, on_time=16.4999, grace=15.0, out_max=23.9, saturday_factor=0.0, work_end=16.5
	),
	ScheduleRule(V2, FULL_DAY, session_cong=1.0, saturday_factor=0.5),
)

SCHEDULE += tuple(
	replace(
		row,
		effective_from=date(2026, 11, 25),
		grace=9.5 if row.session == MORNING and row.check == OUT else row.grace,
	)
	for row in SCHEDULE
	if row.effective_from == V2
)

# (in factor, out factor, late/early request, forgot-out ordinal, annual leave, no credit, công, deducts beyond the
# missed time). A row is flagged when a punch shows the person at work and the score pays less than the session:
# lateness or early leave priced at a fixed share, or a forgotten punch.
_MATRIX = (
	(1, 1, 0, None, 0, 0, 0.5, 0),
	(1, 0, 0, 1, 0, 0, 0.4, 1),
	(1, 0, 0, 2, 0, 0, 0.4, 1),
	(1, 0, 0, None, 0, 0, 0.25, 1),
	(0, 1, 0, None, 0, 0, 0.25, 1),
	(0, 0, 0, None, 0, 0, 0, 0),
	(1, 1, 1, None, 0, 0, 0.25, 1),
	(1, 0, 1, 1, 0, 0, 0.15, 1),
	(1, 0, 1, 2, 0, 0, 0.15, 1),
	(1, 0, 1, None, 0, 0, 0, 1),
	(0, 1, 1, None, 0, 0, 0, 1),
	(0, 0, 1, None, 0, 0, 0, 0),
	(1, 1, 1, None, 1, 0, 0.5, 0),
	(1, 0, 1, 1, 1, 0, 0.4, 1),
	(1, 0, 1, 2, 1, 0, 0.4, 1),
	(1, 0, 1, None, 1, 0, 0.25, 1),
	(0, 1, 1, None, 1, 0, 0.25, 1),
	(0, 0, 1, None, 1, 0, 0, 0),
	(1, 1, 0, None, 0, 1, 0, 0),
	(1, 0, 0, 1, 0, 1, 0, 0),
	(1, 0, 0, 2, 0, 1, 0, 0),
	(1, 0, 0, None, 0, 1, 0, 0),
	(0, 1, 0, None, 0, 1, 0, 0),
	(0, 0, 0, None, 0, 1, 0, 0),
	(1, 0.5, 0, None, 0, 0, 0.25, 1),
	(0.5, 0.5, 0, None, 0, 0, 0, 1),
	(0.5, 0, 0, 1, 0, 0, 0.15, 1),
	(0.5, 0, 0, 2, 0, 0, 0.15, 1),
	(0.5, 0, 0, None, 0, 0, 0, 1),
	(0, 0.5, 0, None, 0, 0, 0, 1),
	(0.5, 1, 0, None, 0, 0, 0.25, 1),
	(0, 0, 1, None, 1, 1, 0, 0),
	(0, 1, 1, None, 1, 1, 0, 0),
)
SCORES = tuple(
	ScoreRule(V1, i, o, bool(req), ordinal, bool(leave), bool(ktc), cong, bool(flag))
	for i, o, req, ordinal, leave, ktc, cong, flag in _MATRIX
)
