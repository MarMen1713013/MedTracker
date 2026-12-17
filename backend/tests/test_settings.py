import unittest
from datetime import datetime
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import main, models, schemas
from app.routers import settings


class SettingValidationTests(unittest.TestCase):
    def test_normalizes_valid_retention(self):
        self.assertEqual(settings._validate_setting_value("backup_retention_days", "030"), "30")

    def test_rejects_invalid_retention(self):
        with self.assertRaises(HTTPException):
            settings._validate_setting_value("backup_retention_days", "-1")
        with self.assertRaises(HTTPException):
            settings._validate_setting_value("backup_retention_days", "forever")


class NotificationScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_uses_saved_hour_and_defaults_to_configuration(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        models.Setting.__table__.create(engine)
        session = sessionmaker(bind=engine)
        with (
            patch.object(settings.app_settings, "notification_hour", 8),
            patch.object(main, "SessionLocal", session),
            patch.object(main, "run_migrations"),
            patch.object(main, "run_daily_therapy_stock_update"),
            patch.object(main, "scheduler") as scheduler,
        ):
            for value, expected_hour in [(None, 8), ("0", 0), ("17", 17), (None, 8)]:
                with session() as db:
                    settings.update_setting("notification_hour", schemas.SettingUpdate(value=value), db, None)
                    values = {item["key"]: item["value"] for item in settings.list_settings(db, None)}
                    self.assertEqual(values["notification_hour"], str(expected_hour))

                scheduler.reset_mock()
                async with main.lifespan(main.app):
                    notification_job = next(
                        call for call in scheduler.add_job.call_args_list
                        if call.kwargs["id"] == "daily_notifications"
                    )
                    trigger = notification_job.args[1]
                    day = datetime(2026, 12, 1, tzinfo=main.APP_TIMEZONE)
                    self.assertEqual(trigger.get_next_fire_time(None, day).hour, expected_hour)


if __name__ == "__main__":
    unittest.main()
