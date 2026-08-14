"""Tests for date normalisation.

The governing rule is that the pipeline must never assert precision the source
did not supply. BODS date fields are constrained to YYYY-MM-DD, so partial
dates have to be rounded — per the BODS dates guidance, to the first day of the
month or the first day of the year — and the rounding has to be reported so
callers can annotate it.
"""

from bods_kyckr.utils.dates import (
    normalize_date,
    normalize_date_with_precision,
    normalize_datetime,
)


class TestFullDates:
    def test_iso_date(self):
        assert normalize_date_with_precision("2022-03-15") == ("2022-03-15", "day")

    def test_iso_datetime(self):
        assert normalize_date_with_precision("2022-03-15T09:30:00Z") == (
            "2022-03-15",
            "day",
        )

    def test_slashed_day_first(self):
        assert normalize_date_with_precision("15/03/2022") == ("2022-03-15", "day")

    def test_long_form(self):
        assert normalize_date_with_precision("01 November 2018") == (
            "2018-11-01",
            "day",
        )


class TestPartialDates:
    def test_iso_month_rounds_to_first_of_month(self):
        assert normalize_date_with_precision("2022-03") == ("2022-03-01", "month")

    def test_iso_year_rounds_to_first_of_year(self):
        assert normalize_date_with_precision("2022") == ("2022-01-01", "year")

    def test_month_name_and_year_rounds_to_first_of_month(self):
        # Regression: dateutil's default fills missing components from TODAY,
        # so this used to become 2018-11-<today's day> — a date the source
        # never asserted, changing with every run.
        assert normalize_date_with_precision("November 2018") == (
            "2018-11-01",
            "month",
        )

    def test_abbreviated_month_and_year(self):
        assert normalize_date_with_precision("Mar 2022") == ("2022-03-01", "month")

    def test_partial_date_never_uses_todays_day(self):
        from datetime import date

        result = normalize_date("November 2018")
        assert result == "2018-11-01"
        # Guard the specific failure mode rather than just the happy path.
        assert not result.endswith("-{:02d}".format(date.today().day)) or (
            date.today().day == 1
        )


class TestUnusable:
    def test_none(self):
        assert normalize_date_with_precision(None) is None

    def test_empty(self):
        assert normalize_date_with_precision("") is None

    def test_whitespace(self):
        assert normalize_date_with_precision("   ") is None

    def test_garbage(self):
        assert normalize_date_with_precision("not a date at all") is None

    def test_bare_day_and_month_has_no_year(self):
        # Without a year this is not a usable BODS date; inventing the current
        # year would be the same class of error as inventing a day.
        assert normalize_date_with_precision("15 March") is None


class TestNormalizeDateWrapper:
    def test_returns_string_only(self):
        assert normalize_date("2022-03") == "2022-03-01"

    def test_returns_none_for_garbage(self):
        assert normalize_date("nonsense") is None


class TestNormalizeDatetime:
    def test_iso_datetime(self):
        assert normalize_datetime("2022-03-15T09:30:00Z") == "2022-03-15T09:30:00Z"

    def test_offset_converted_to_utc(self):
        assert normalize_datetime("2022-03-15T10:30:00+01:00") == (
            "2022-03-15T09:30:00Z"
        )

    def test_garbage(self):
        assert normalize_datetime("nonsense") is None

    def test_none(self):
        assert normalize_datetime(None) is None
