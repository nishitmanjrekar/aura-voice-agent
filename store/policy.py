"""Return and warranty rules. Pure functions: no database, no LLM.
All values are mock policy for this demo store."""
import calendar
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
HIGH_VALUE_PAISE = 20_000_00
REASONS = ("defective", "damaged", "wrong_item", "changed_mind", "unclear")


def add_months(day, months):
    y, m = divmod(day.month - 1 + months, 12)
    year, month = day.year + y, m + 1
    return day.replace(year=year, month=month,
                       day=min(day.day, calendar.monthrange(year, month)[1]))


def evaluate(*, status, delivered_at: datetime | None, price_paise,
             return_window_days, warranty_months, reason, now: datetime):
    def result(options, why, human=False):
        return {"options": options, "why": why, "needs_human": human}

    if reason not in REASONS:
        reason = "unclear"
    if status == "processing":
        return result(["cancel"], "not_yet_shipped", human=price_paise >= HIGH_VALUE_PAISE)
    if status != "delivered" or delivered_at is None:
        return result([], "not_delivered")
    # Count calendar days in India time; delivery day is day 0.
    delivered = delivered_at.astimezone(IST).date()
    today = now.astimezone(IST).date()
    if reason == "unclear":
        return result([], "reason_unclear", human=True)

    high_value = price_paise >= HIGH_VALUE_PAISE
    if (today - delivered).days <= return_window_days:
        options = ["return"] if reason == "changed_mind" else ["return", "replacement"]
        return result(options, "within_return_window", human=high_value)
    faulty = reason == "defective"
    if faulty and today <= add_months(delivered, warranty_months):
        # A technician or agent decides warranty claims, never the bot.
        return result(["warranty"], "within_warranty", human=True)
    return result([], "outside_return_window_and_warranty_cover")
