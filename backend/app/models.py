from datetime import datetime, date
from sqlalchemy import (
    Column, Integer, String, Boolean, Text, Date, DateTime,
    Numeric, ForeignKey, func
)
from sqlalchemy.orm import relationship
from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    is_admin = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Medication(Base):
    __tablename__ = "medications"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    active_ingredient = Column(String(500), nullable=True)
    dosage = Column(String(100), nullable=True)
    unit = Column(String(50), nullable=False)
    notification_threshold_days = Column(Integer, default=10, nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    therapies = relationship("Therapy", back_populates="medication", cascade="all, delete-orphan")
    stock_entries = relationship("StockEntry", back_populates="medication", cascade="all, delete-orphan")


class Therapy(Base):
    __tablename__ = "therapies"

    id = Column(Integer, primary_key=True, index=True)
    medication_id = Column(Integer, ForeignKey("medications.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    dose_per_intake = Column(Numeric(8, 4), nullable=False)
    intakes_per_period = Column("intakes_per_day", Integer, nullable=False)
    period_unit = Column(String(5), default="day", server_default="day", nullable=False)
    period_length = Column(Integer, default=1, server_default="1", nullable=False)
    start_date = Column(Date, default=date.today, nullable=False)
    end_date = Column(Date, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    medication = relationship("Medication", back_populates="therapies")
    suspensions = relationship(
        "TherapySuspension", back_populates="therapy", cascade="all, delete-orphan"
    )
    schedule_history = relationship(
        "TherapyScheduleHistory", cascade="all, delete-orphan",
        order_by="TherapyScheduleHistory.effective_until",
    )


class TherapySuspension(Base):
    __tablename__ = "therapy_suspensions"

    id = Column(Integer, primary_key=True)
    therapy_id = Column(
        Integer, ForeignKey("therapies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    suspended_on = Column(Date, nullable=False)
    resumed_on = Column(Date, nullable=True)

    therapy = relationship("Therapy", back_populates="suspensions")


class TherapyScheduleHistory(Base):
    __tablename__ = "therapy_schedule_history"

    therapy_id = Column(
        Integer, ForeignKey("therapies.id", ondelete="CASCADE"), primary_key=True
    )
    effective_until = Column(Date, primary_key=True)
    dose_per_intake = Column(Numeric(8, 4), nullable=False)
    intakes_per_period = Column(Integer, nullable=False)
    period_unit = Column(String(5), nullable=False)
    period_length = Column(Integer, nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=True)


class StockEntry(Base):
    __tablename__ = "stock_entries"

    id = Column(Integer, primary_key=True, index=True)
    medication_id = Column(Integer, ForeignKey("medications.id", ondelete="CASCADE"), nullable=False)
    quantity = Column(Numeric(10, 4), nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    medication = relationship("Medication", back_populates="stock_entries")


class TherapyStockUsage(Base):
    __tablename__ = "therapy_stock_usage"

    medication_id = Column(
        Integer, ForeignKey("medications.id", ondelete="CASCADE"), primary_key=True
    )
    usage_date = Column(Date, primary_key=True, index=True)


class Setting(Base):
    __tablename__ = "settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text, nullable=True)
