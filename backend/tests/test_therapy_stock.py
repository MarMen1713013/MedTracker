import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models, schemas
from app.routers import therapies
from app.services import therapy_stock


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
        return therapies.create_therapy(
            schemas.TherapyCreate(
                medication_id=self.medication.id,
                dose_per_intake=1,
                intakes_per_day=1,
                start_date=date(2026, 12, 1),
                **fields,
            ),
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
