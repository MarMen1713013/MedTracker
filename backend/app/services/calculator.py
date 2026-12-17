from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from app import models, schemas
from app.config import settings

Schedule = models.Therapy | models.TherapyScheduleHistory
AVERAGE_DAYS_PER_MONTH = Decimal("30.436875")
DAYS_PER_PERIOD_UNIT = {"day": Decimal(1), "week": Decimal(7), "month": AVERAGE_DAYS_PER_MONTH}


def therapy_today() -> date:
    return datetime.now(ZoneInfo(settings.tz)).date()


def schedule_applies_on_date(schedule: Schedule, target_date: date) -> bool:
    return schedule.start_date <= target_date and (
        schedule.end_date is None or target_date <= schedule.end_date
    )


def therapy_is_suspended_on_date(therapy: models.Therapy, target_date: date) -> bool:
    return any(
        suspension.suspended_on <= target_date
        and (suspension.resumed_on is None or target_date < suspension.resumed_on)
        for suspension in therapy.suspensions
    )


def therapy_daily_dose(therapy: models.Therapy) -> Decimal:
    period_dose = Decimal(therapy.dose_per_intake) * therapy.intakes_per_period
    if therapy.period_unit == "hour":
        return period_dose * 24 / therapy.period_length
    return period_dose / (DAYS_PER_PERIOD_UNIT[therapy.period_unit] * therapy.period_length)


def month_anniversary(start_date: date, months: int) -> int:
    year, month = divmod(start_date.year * 12 + start_date.month - 1 + months, 12)
    day = min(start_date.day, monthrange(year, month + 1)[1])
    # Calendar month lengths repeat every 400 years. Ordinals can also
    # represent intervals whose next boundary exceeds datetime.date.max.
    cycles, year_in_cycle = divmod(year - 1, 400)
    return date(year_in_cycle + 1, month + 1, day).toordinal() + cycles * 146097


def intakes_on_date(schedule: Schedule, target_date: date) -> int:
    elapsed_days = (target_date - schedule.start_date).days
    if schedule.period_unit == "month":
        elapsed_months = (
            (target_date.year - schedule.start_date.year) * 12
            + target_date.month - schedule.start_date.month
        )
        cycle_month = elapsed_months // schedule.period_length * schedule.period_length
        cycle_start = month_anniversary(schedule.start_date, cycle_month)
        if target_date.toordinal() < cycle_start:
            cycle_month -= schedule.period_length
            cycle_start = month_anniversary(schedule.start_date, cycle_month)
        start = target_date.toordinal() - cycle_start
        end = start + 1
        length = month_anniversary(schedule.start_date, cycle_month + schedule.period_length) - cycle_start
    elif schedule.period_unit == "hour":
        start = elapsed_days * 24
        end = start + 24
        length = schedule.period_length
    else:
        start = elapsed_days
        end = start + 1
        length = schedule.period_length * (7 if schedule.period_unit == "week" else 1)

    # Each period starts with a dose. Count the evenly spaced doses whose
    # calendar day (or hour for hourly schedules) falls in [start, end).
    return (
        (end * schedule.intakes_per_period + length - 1) // length
        - (start * schedule.intakes_per_period + length - 1) // length
    )


def therapy_dose_on_date(therapy: models.Therapy, target_date: date) -> Decimal:
    schedule = next(
        (item for item in therapy.schedule_history if target_date < item.effective_until),
        therapy,
    )
    if not schedule_applies_on_date(schedule, target_date) or therapy_is_suspended_on_date(
        therapy, target_date
    ):
        return Decimal(0)
    return Decimal(schedule.dose_per_intake) * intakes_on_date(schedule, target_date)


def compute_stock_level(medication: models.Medication) -> schemas.StockLevel:
    today = therapy_today()

    remaining = sum(
        Decimal(str(entry.quantity)) for entry in medication.stock_entries
    )

    daily_dose = Decimal("0")
    active_therapy_count = 0

    for therapy in medication.therapies:
        if therapy.is_active and schedule_applies_on_date(therapy, today):
            daily_dose += therapy_daily_dose(therapy)
            active_therapy_count += 1

    days_remaining: Optional[Decimal] = None
    if daily_dose > 0:
        days_remaining = remaining / daily_dose

    return schemas.StockLevel(
        medication=medication,
        remaining_quantity=remaining,
        days_remaining=days_remaining,
        daily_dose=daily_dose,
        therapies_active=active_therapy_count,
    )
