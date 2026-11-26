"""Informe semanal de costes de la cuenta AWS (Cost Explorer).

Una sola llamada a GetCostAndUsage (cuesta $0.01) con granularidad diaria
de los últimos 14 días, agrupada por servicio; se suma en Python por semana.
Es el coste de toda la cuenta, no solo de este proyecto (la cuenta es
compartida con otros proyectos).
"""
import datetime as dt
import html
from collections import defaultdict

TOP_SERVICES = 5
# Por debajo de esto no se lista un servicio (ruido de céntimos).
MIN_SERVICE_USD = 0.01


def week_ranges(today: dt.date) -> tuple[tuple[dt.date, dt.date], tuple[dt.date, dt.date]]:
    """(semana_actual, semana_anterior) como rangos [inicio, fin) de 7 días
    completos que terminan ayer. Cost Explorer trata `End` como exclusivo."""
    this_start = today - dt.timedelta(days=7)
    prev_start = today - dt.timedelta(days=14)
    return (this_start, today), (prev_start, this_start)


def fetch_weekly_costs(ce_client, today: dt.date) -> tuple[dict[str, float], dict[str, float]]:
    (this_start, this_end), (prev_start, _) = week_ranges(today)
    kwargs = {
        "TimePeriod": {"Start": prev_start.isoformat(), "End": this_end.isoformat()},
        "Granularity": "DAILY",
        "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
        # Sin créditos ni reembolsos: interesa el consumo real.
        "Filter": {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}},
    }
    this_week: dict[str, float] = defaultdict(float)
    prev_week: dict[str, float] = defaultdict(float)
    while True:
        resp = ce_client.get_cost_and_usage(**kwargs)
        for day in resp["ResultsByTime"]:
            day_start = dt.date.fromisoformat(day["TimePeriod"]["Start"])
            bucket = this_week if day_start >= this_start else prev_week
            for group in day.get("Groups", []):
                bucket[group["Keys"][0]] += float(group["Metrics"]["UnblendedCost"]["Amount"])
        token = resp.get("NextPageToken")
        if not token:
            break
        kwargs["NextPageToken"] = token
    return dict(this_week), dict(prev_week)


def _delta(current: float, previous: float) -> str:
    if previous < MIN_SERVICE_USD:
        return "nuevo" if current >= MIN_SERVICE_USD else "="
    change = (current - previous) / previous * 100
    if abs(change) < 1:
        return "="
    return f"{'▲' if change > 0 else '▼'} {change:+.0f}%"


def format_cost_report(this_week: dict[str, float], prev_week: dict[str, float]) -> str:
    total = sum(this_week.values())
    prev_total = sum(prev_week.values())
    lines = [f"💸 <b>Coste AWS (cuenta), últimos 7 días: ${total:.2f}</b> ({_delta(total, prev_total)} vs semana anterior)"]

    top = sorted(
        ((svc, amount) for svc, amount in this_week.items() if amount >= MIN_SERVICE_USD),
        key=lambda kv: kv[1],
        reverse=True,
    )[:TOP_SERVICES]
    for svc, amount in top:
        lines.append(f"• {html.escape(svc)}: ${amount:.2f} ({_delta(amount, prev_week.get(svc, 0.0))})")
    if not top:
        lines.append("• Sin consumo relevante")
    return "\n".join(lines)
