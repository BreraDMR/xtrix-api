"""The salon's payroll settings (F1.1). Owner-level, like notification settings and feature switches."""
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.notification_access import section_business_id
from app.db.models.business import Business
from app.db.models.user import User
from app.schemas.payroll_settings import PayrollSettingsIn, PayrollSettingsOut

router = APIRouter()


def _out(business: Business) -> PayrollSettingsOut:
    return PayrollSettingsOut(materials_mode=business.payroll_materials_mode, tips_enabled=business.tips_enabled,
                              tips_share=float(business.payroll_tips_share),
                              sales_share=float(business.payroll_sales_share))


@router.get("", response_model=PayrollSettingsOut, summary="The salon's payroll settings")
def get_settings(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                 locale: str = Depends(deps.get_locale)):
    return _out(db.get(Business, section_business_id(db, current_user, locale, "payroll", "view")))


@router.put("", response_model=PayrollSettingsOut, summary="Change the salon's payroll settings; only the fields sent")
def put_settings(payload: PayrollSettingsIn, db: Session = Depends(deps.get_db),
                 current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business = db.get(Business, section_business_id(db, current_user, locale, "payroll", "edit"))
    sent = payload.model_dump(exclude_unset=True)
    if 'materials_mode' in sent:
        business.payroll_materials_mode = sent['materials_mode']
    if 'tips_enabled' in sent:
        business.tips_enabled = sent['tips_enabled']
    if 'tips_share' in sent:
        business.payroll_tips_share = Decimal(str(sent['tips_share'])).quantize(Decimal('.01'))
    if 'sales_share' in sent:
        business.payroll_sales_share = Decimal(str(sent['sales_share'])).quantize(Decimal('.01'))
    db.commit()
    return _out(business)
