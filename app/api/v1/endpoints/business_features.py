"""The salon's feature switches (registry: app/api/core/features.py).

Everyone in the salon can read them - the screens hide what is off. The owner flips them, or staff whose role
gives "settings: edit" (W66); a paid one is switched on only by the platform.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import features
from app.api.core.i18n import _
from app.api.core.permissions import get_user_business_id
from app.api.core.role_section import role_section_business_id
from app.db.models.user import User
from app.schemas.business_feature import FeatureStateOut, FeatureSwitchIn

router = APIRouter()


def _list(db: Session, business_id: int) -> list[FeatureStateOut]:
    current = features.states(db, business_id)
    return [
        FeatureStateOut(key=key, enabled=current[key], default=f.default, requires=list(f.requires), paid=f.paid)
        for key, f in features.REGISTRY.items()
    ]


@router.get("", response_model=list[FeatureStateOut], summary="The salon's feature switches")
def list_features(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    business_id = get_user_business_id(current_user, db)
    if not business_id:
        raise HTTPException(status_code=404, detail=_("business_not_found", locale))
    return _list(db, business_id)


@router.put("/{key}", response_model=FeatureStateOut, summary="Switch one feature on or off for the salon")
def switch_feature(
    key: str,
    payload: FeatureSwitchIn,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
    locale: str = Depends(deps.get_locale),
):
    # the salon owner (or an admin), or staff whose role gives "settings: edit" (W65, W66)
    business_id = role_section_business_id(db, current_user, locale, "settings")
    feature = features.REGISTRY.get(key)
    if feature is not None and feature.paid and payload.enabled and current_user.role != "admin":
        # a paid feature is switched on by the platform when the salon pays; the owner may switch it off
        raise HTTPException(status_code=403, detail={"code": "feature_paid", "message": _("feature_paid", locale)})
    features.set_enabled(db, business_id, key, payload.enabled, locale)
    db.commit()
    return next(item for item in _list(db, business_id) if item.key == key)
