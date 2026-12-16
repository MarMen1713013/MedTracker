import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models, schemas
from app.routers import stock, therapies
from app.services import therapy_stock
from app.services.calculator import therapy_daily_dose, therapy_dose_on_date


class TherapyStockTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        models.Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine, autoflush=False)
        self.db = self.session()
        self.addCleanup(self.db.close)
        self.user = models.User(username="test-user", hashed_password="unused")
        self.medication = models.Medication(name="Farmaco", unit="compresse")
        self.db.add_all([self.user, self.medication])
        self.db.commit()

    def create_therapy(self, **fields):
        data = {
            "medication_id": self.medication.id,
            "dose_per_intake": 1,
            "intakes_per_day": 1,
            "start_date": date(2026, 12, 1),
            **fields,
        }
        return therapies.create_therapy(
            schemas.TherapyCreate(**data),
            db=self.db,
            current_user=self.user,
        )

    def backfill(self, through):
        with patch.object(therapy_stock, "SessionLocal", self.session):
            return therapy_stock.backfill_therapy_usage_entries(through)

    def stock_by_date(self):
        return {
            entry.notes: entry.quantity
            for entry in self.db.query(models.StockEntry).all()
        }

    def test_suspend_and_resume_exclude_pause_even_after_scheduler_downtime(self):
        therapy = self.create_therapy()
        self.create_therapy()
        with patch.object(therapies, "therapy_today", return_value=date(2026, 12, 3)):
            therapies.deactivate_therapy(therapy.id, db=self.db, current_user=self.user)
            therapies.deactivate_therapy(therapy.id, db=self.db, current_user=self.user)
        self.assertEqual(self.backfill(date(2026, 12, 3)), 3)

        with patch.object(therapies, "therapy_today", return_value=date(2026, 12, 5)):
            therapies.update_therapy(
                therapy.id, schemas.TherapyUpdate(is_active=True), db=self.db, current_user=self.user
            )
        self.assertEqual(self.backfill(date(2026, 12, 5)), 2)
        self.assertEqual(self.backfill(date(2026, 12, 5)), 0)
        self.assertEqual(
            self.stock_by_date(),
            {
                "uso per terapia del 20261201": Decimal("-2"),
                "uso per terapia del 20261202": Decimal("-2"),
                "uso per terapia del 20261203": Decimal("-1"),
                "uso per terapia del 20261204": Decimal("-1"),
                "uso per terapia del 20261205": Decimal("-2"),
            },
        )

    def test_initially_inactive_therapy_begins_charging_on_activation(self):
        therapy = self.create_therapy(is_active=False)
        self.assertEqual(self.backfill(date(2026, 12, 3)), 0)
        with patch.object(therapies, "therapy_today", return_value=date(2026, 12, 4)):
            therapies.activate_therapy(therapy.id, db=self.db, current_user=self.user)
        self.assertEqual(self.backfill(date(2026, 12, 4)), 1)
        self.assertEqual(self.stock_by_date(), {"uso per terapia del 20261204": Decimal("-1")})

    def test_hourly_frequency_counts_actual_intakes_per_day(self):
        therapy = self.create_therapy(period_unit="hour", period_length=10)
        self.assertEqual(therapy_daily_dose(therapy), Decimal("2.4"))
        self.assertEqual(therapy_dose_on_date(therapy, date(2026, 12, 1)), 3)
        self.assertEqual(therapy_dose_on_date(therapy, date(2026, 12, 2)), 2)

    def test_weekly_intakes_are_spread_within_the_week(self):
        self.create_therapy(period_unit="week", intakes_per_period=2)
        self.assertEqual(self.backfill(date(2026, 12, 8)), 3)
        self.assertEqual(
            self.stock_by_date(),
            {
                "uso per terapia del 20261201": Decimal("-1"),
                "uso per terapia del 20261204": Decimal("-1"),
                "uso per terapia del 20261208": Decimal("-1"),
            },
        )

    def test_monthly_frequency_clamps_end_of_month_and_returns_to_original_day(self):
        therapy = self.create_therapy(period_unit="month", start_date=date(2026, 1, 31))
        for day in (date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)):
            self.assertEqual(therapy_dose_on_date(therapy, day), 1)
        self.assertEqual(therapy_dose_on_date(therapy, date(2026, 3, 28)), 0)

    def test_frequency_edits_leave_previous_intake_dates_and_doses_intact(self):
        therapy = self.create_therapy(period_unit="week")
        with patch.object(therapies, "therapy_today", return_value=date(2026, 12, 4)):
            for dose in (2, 3):
                therapies.update_therapy(
                    therapy.id, schemas.TherapyUpdate(period_unit="day", dose_per_intake=dose),
                    db=self.db, current_user=self.user,
                )
        self.assertEqual(self.backfill(date(2026, 12, 4)), 2)
        self.assertEqual(
            self.stock_by_date(),
            {
                "uso per terapia del 20261201": Decimal("-1"),
                "uso per terapia del 20261204": Decimal("-3"),
            },
        )

    def test_editing_or_removing_a_movement_does_not_repeat_the_charge(self):
        self.create_therapy()
        through = date(2026, 12, 1)
        self.assertEqual(self.backfill(through), 1)
        entry = self.db.query(models.StockEntry).one()

        updated = stock.update_stock_entry(
            entry.id, schemas.StockEntryUpdate(notes="Correzione", quantity="-0.5"),
            db=self.db, _=self.user,
        )
        self.assertEqual(self.backfill(through), 0)
        self.assertEqual(self.stock_by_date(), {"Correzione": Decimal("-0.5")})

        stock.delete_stock_entry(updated.id, db=self.db, _=self.user)
        self.assertEqual(self.backfill(through), 0)
        self.assertEqual(self.stock_by_date(), {})
