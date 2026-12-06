"""The salon's payroll settings (F1.1). Owner-level, like notification settings and feature switches."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.notification_access import notification_business_id
from app.db.models.business import Business
from app.db.models.user import User
from app.schemas.payroll_settings import PayrollSettingsIn, PayrollSettingsOut

router = APIRouter()


def _out(business: Business) -> PayrollSettingsOut:
    return PayrollSettingsOut(materials_mode=business.payroll_materials_mode)


@router.get("", response_model=PayrollSettingsOut, summary="The salon's payroll settings")
def get_settings(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                 locale: str = Depends(deps.get_locale)):
    return _out(db.get(Business, notification_business_id(db, current_user, locale)))


@router.put("", response_model=PayrollSettingsOut, summary="Change the salon's payroll settings")
def put_settings(payload: PayrollSettingsIn, db: Session = Depends(deps.get_db),
                 current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business = db.get(Business, notification_business_id(db, current_user, locale))
    business.payroll_materials_mode = payload.materials_mode
    db.commit()
    return _out(business)
