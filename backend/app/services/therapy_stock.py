import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.database import SessionLocal
from app.services.calculator import therapy_dose_on_date, therapy_today

logger = logging.getLogger(__name__)

AUTO_USAGE_NOTE_PREFIX = "uso per terapia del "


def therapy_usage_note(target_date: date) -> str:
    return f"{AUTO_USAGE_NOTE_PREFIX}{target_date.strftime('%Y%m%d')}"


def record_therapy_usage_for_date(target_date: date, db: Session) -> int:
    created_entries = 0
    note = therapy_usage_note(target_date)
    entry_created_at = datetime.combine(target_date + timedelta(days=1), time.min)

    medications = (
        db.query(models.Medication)
        .options(
            selectinload(models.Medication.therapies).options(
                selectinload(models.Therapy.suspensions),
                selectinload(models.Therapy.schedule_history),
            )
        )
        .order_by(models.Medication.id)
        .with_for_update(key_share=True)
        .all()
    )
    recorded_medications = set(db.scalars(
        select(models.TherapyStockUsage.medication_id)
        .where(models.TherapyStockUsage.usage_date == target_date)
    ))
    for medication in medications:
        if medication.id in recorded_medications:
            continue

        daily_total = Decimal("0")

        for therapy in medication.therapies:
            daily_total += therapy_dose_on_date(therapy, target_date)

        if daily_total <= 0:
            continue

        db.add_all([
            models.TherapyStockUsage(medication_id=medication.id, usage_date=target_date),
            models.StockEntry(
                medication_id=medication.id,
                quantity=-daily_total,
                notes=note,
                created_at=entry_created_at,
            ),
        ])
        created_entries += 1

    db.commit()

    return created_entries


def backfill_therapy_usage_entries(up_to_date: date | None = None) -> int:
    target_end_date = up_to_date or (therapy_today() - timedelta(days=1))
    db = SessionLocal()

    try:
        start_date = db.query(func.min(models.Therapy.start_date)).scalar()
        history_start = db.query(func.min(models.TherapyScheduleHistory.start_date)).scalar()
        if start_date is not None and history_start is not None:
            start_date = min(start_date, history_start)
        if start_date is None or start_date > target_end_date:
            return 0

        created_entries = 0
        current_date = start_date
        while current_date <= target_end_date:
            created_entries += record_therapy_usage_for_date(current_date, db)
            current_date += timedelta(days=1)

        if created_entries:
            logger.info(
                "Backfilled %s therapy stock entries through %s",
                created_entries,
                target_end_date.isoformat(),
            )
        return created_entries
    except Exception as exc:
        db.rollback()
        logger.error("Error while backfilling therapy stock entries: %s", exc)
        return 0
    finally:
        db.close()

