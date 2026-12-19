from datetime import date

import pytest

from vet_hrm.attendance import calendar


@pytest.mark.parametrize(
	("month", "days"),
	[
		("2026-10", 27),  # Monday to Saturday, every Saturday a whole day
		("2026-11", 23),  # 21 weekdays + 4 half Saturdays
		("2027-01", 23.5),  # 21 weekdays (1/1 inside) + 5 half Saturdays
		("2027-02", 22),  # 20 weekdays (Tết inside) + 4 half Saturdays
	],
)
def test_standard_days(month, days):
	assert calendar.standard_days(month) == days


def test_month_bounds():
	assert calendar.month_bounds("2027-02") == (date(2027, 2, 1), date(2027, 2, 28))
	assert calendar.month_of(date(2027, 1, 31)) == "2027-01"
	assert len(calendar.days_of("2028-02")) == 29


@pytest.mark.parametrize("bad", ["2027-13", "2027-1", "27-01", "2027-01-01", None, 202701])
def test_a_bad_month_is_refused(bad):
	with pytest.raises(ValueError):
		calendar.month_bounds(bad)
