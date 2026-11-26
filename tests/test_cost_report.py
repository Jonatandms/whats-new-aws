import datetime as dt

from cost_report import fetch_weekly_costs, format_cost_report, week_ranges

TODAY = dt.date(2026, 11, 23)


def test_week_ranges_are_full_weeks_ending_yesterday():
    (this_start, this_end), (prev_start, prev_end) = week_ranges(TODAY)
    assert (this_start, this_end) == (dt.date(2026, 11, 16), TODAY)  # End exclusivo
    assert (prev_start, prev_end) == (dt.date(2026, 11, 9), dt.date(2026, 11, 16))


class FakeCE:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get_cost_and_usage(self, **kwargs):
        self.calls.append(kwargs)
        return self.pages[len(self.calls) - 1]


def _day(date, costs):
    return {
        "TimePeriod": {"Start": date},
        "Groups": [{"Keys": [svc], "Metrics": {"UnblendedCost": {"Amount": str(v)}}} for svc, v in costs.items()],
    }


def test_fetch_splits_days_into_weeks_and_follows_pagination():
    ce = FakeCE([
        {"ResultsByTime": [_day("2026-11-10", {"Lambda": 1.0}), _day("2026-11-16", {"Lambda": 2.0})], "NextPageToken": "t"},
        {"ResultsByTime": [_day("2026-11-22", {"Lambda": 0.5, "S3": 0.25})]},
    ])

    this_week, prev_week = fetch_weekly_costs(ce, TODAY)

    assert this_week == {"Lambda": 2.5, "S3": 0.25}
    assert prev_week == {"Lambda": 1.0}
    assert ce.calls[0]["TimePeriod"] == {"Start": "2026-11-09", "End": "2026-11-23"}
    assert ce.calls[1]["NextPageToken"] == "t"


def test_format_cost_report_total_delta_and_top_services():
    text = format_cost_report(
        {"Amazon CloudFront": 3.0, "AWS Lambda": 1.0, "Tax": 0.001, "Amazon S3": 0.5},
        {"Amazon CloudFront": 2.0, "AWS Lambda": 1.0},
    )
    lines = text.split("\n")
    assert "$4.50" in lines[0] and "▲ +50%" in lines[0]
    assert lines[1].startswith("• Amazon CloudFront: $3.00 (▲ +50%)")
    assert "AWS Lambda: $1.00 (=)" in text
    assert "Amazon S3: $0.50 (nuevo)" in text
    assert "Tax" not in text  # por debajo del mínimo


def test_format_cost_report_without_usage():
    assert "Sin consumo relevante" in format_cost_report({}, {})
