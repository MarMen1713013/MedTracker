from typing import List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app import models, schemas
from app.auth import get_current_user
from app.services.calculator import therapy_today

router = APIRouter(prefix="/api/therapies", tags=["therapies"])
SCHEDULE_FIELDS = (
    "dose_per_intake", "intakes_per_period", "period_unit", "period_length", "start_date", "end_date",
)


def _get_therapy_or_404(
    therapy_id: int, user_id: int, db: Session, *, for_update: bool = False
) -> models.Therapy:
    query = db.query(models.Therapy).filter(models.Therapy.id == therapy_id)
    if for_update:
        query = query.with_for_update()
    therapy = query.first()
    if not therapy:
        raise HTTPException(status_code=404, detail="Therapy not found")
    # Allow access if therapy has no owner (legacy data) or if owner matches
    if therapy.user_id is not None and therapy.user_id != user_id:
        raise HTTPException(status_code=403, detail="Not your therapy")
    return therapy


def _set_therapy_active(therapy: models.Therapy, is_active: bool) -> None:
    if therapy.is_active == is_active:
        return

    today = therapy_today()
    if is_active:
        for suspension in therapy.suspensions:
            if suspension.resumed_on is None:
                # A pause canceled on the same day has no effect on daily stock.
                suspension.resumed_on = max(today, suspension.suspended_on)
    else:
        therapy.suspensions.append(models.TherapySuspension(suspended_on=today))
    therapy.is_active = is_active


@router.get("", response_model=List[schemas.TherapyOut])
def list_therapies(
    medication_id: int = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = db.query(models.Therapy).filter(
        (models.Therapy.user_id == current_user.id) | (models.Therapy.user_id.is_(None))
    )
    if medication_id is not None:
        q = q.filter(models.Therapy.medication_id == medication_id)
    return q.order_by(models.Therapy.start_date.desc()).all()


@router.post("", response_model=schemas.TherapyOut, status_code=201)
def create_therapy(
    payload: schemas.TherapyCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    med = db.query(models.Medication).filter(models.Medication.id == payload.medication_id).first()
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found")
    therapy = models.Therapy(
        **payload.model_dump(exclude={"start_date"}),
        start_date=payload.start_date if "start_date" in payload.model_fields_set else therapy_today(),
        user_id=current_user.id,
    )
    if not therapy.is_active:
        therapy.suspensions.append(models.TherapySuspension(suspended_on=therapy.start_date))
    db.add(therapy)
    db.commit()
    db.refresh(therapy)
    return therapy


@router.get("/{therapy_id}", response_model=schemas.TherapyOut)
def get_therapy(
    therapy_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return _get_therapy_or_404(therapy_id, current_user.id, db)


@router.patch("/{therapy_id}", response_model=schemas.TherapyOut)
def update_therapy(
    therapy_id: int,
    payload: schemas.TherapyUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    therapy = _get_therapy_or_404(therapy_id, current_user.id, db, for_update=True)
    changes = payload.model_dump(exclude_unset=True, exclude={"is_active"})
    # Keep the cadence used for previous days before changing a schedule.
    # A second edit on the same day must retain the original snapshot.
    today = therapy_today()
    schedule_changed = any(
        field in changes and changes[field] != getattr(therapy, field) for field in SCHEDULE_FIELDS
    )
    if schedule_changed and therapy.start_date < today:
        if not therapy.schedule_history or therapy.schedule_history[-1].effective_until != today:
            therapy.schedule_history.append(models.TherapyScheduleHistory(
                effective_until=today,
                **{field: getattr(therapy, field) for field in SCHEDULE_FIELDS},
            ))
    for field, value in changes.items():
        setattr(therapy, field, value)
    if payload.is_active is not None:
        _set_therapy_active(therapy, payload.is_active)
    db.commit()
    db.refresh(therapy)
    return therapy


@router.post("/{therapy_id}/activate", response_model=schemas.TherapyOut)
def activate_therapy(
    therapy_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    therapy = _get_therapy_or_404(therapy_id, current_user.id, db, for_update=True)
    _set_therapy_active(therapy, True)
    db.commit()
    db.refresh(therapy)
    return therapy


@router.post("/{therapy_id}/deactivate", response_model=schemas.TherapyOut)
def deactivate_therapy(
    therapy_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    therapy = _get_therapy_or_404(therapy_id, current_user.id, db, for_update=True)
    _set_therapy_active(therapy, False)
    db.commit()
    db.refresh(therapy)
    return therapy


@router.delete("/{therapy_id}", status_code=204)
def delete_therapy(
    therapy_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    therapy = _get_therapy_or_404(therapy_id, current_user.id, db)
    db.delete(therapy)
    db.commit()
