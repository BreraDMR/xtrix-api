"""The registry of salon features and the one place the API checks them.

A new feature goes into REGISTRY before its code. A salon row in business_features overrides
the default; no row means the default, so adding a feature here never changes a salon by itself.
A feature is on only while everything it requires is on too.
"""
from dataclasses import dataclass

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.i18n import _
from app.api.core.permissions import get_user_business_id
from app.db.models.business_feature import BusinessFeature
from app.db.models.user import User


@dataclass(frozen=True)
class Feature:
    key: str
    default: bool
    requires: tuple[str, ...] = ()
    paid: bool = False


REGISTRY: dict[str, Feature] = {f.key: f for f in (
    Feature("loyalty", default=True),
    Feature("waitlist", default=True),
    Feature("campaigns", default=True),
    Feature("questionnaires", default=True),
    Feature("assistant", default=True),
    # D, E, H (decided 08.12): on by default, so no salon loses what it uses; off closes the staff screens and
    # stops new use, the data stays
    Feature("client_fields", default=True),
    Feature("client_segments", default=True),
    Feature("reviews", default=True),
    Feature("visit_series", default=True),
    Feature("resources", default=True),
    # W69: the questionnaire link in visit reminders - off by default, it changes what real clients receive
    Feature("questionnaire_reminder", default=False, requires=("questionnaires",)),
    # decision 09.12: beauty salons don't need them, so off until a salon asks
    Feature("group_classes", default=False),
    # C4: visit messages fall back to the salon's WhatsApp / SMS; the order is in the config
    Feature("channel_chain", default=False),
    # XT-1228: the route of each client message, in the config; off - everything goes by e-mail and the bot
    Feature("message_routes", default=True),
    # C10, decision 06.12: a separate paid feature; off until the platform turns it on for a salon
    Feature("ai_admin", default=False, paid=True),
    # D10 (23.12): the salon's data to its owners on a schedule; interval and channel live in the row's config
    Feature("auto_export", default=False),
    # I5 (23.12): the salon's GA4 / Meta Pixel on its booking page; the ids live in the row's config
    Feature("web_analytics", default=False),
)}


class FeatureDisabled(HTTPException):
    def __init__(self, key: str, locale: str | None):
        super().__init__(status_code=403, detail={"message": _("feature_disabled", locale), "feature": key})


def _own_choices(db: Session, business_id: int) -> dict[str, bool]:
    rows = db.query(BusinessFeature.key, BusinessFeature.enabled).filter(BusinessFeature.business_id == business_id)
    return {key: enabled for key, enabled in rows}


def _resolve(registry: dict[str, Feature], choices: dict[str, bool], key: str, seen: frozenset = frozenset()) -> bool:
    feature = registry[key]
    if not choices.get(key, feature.default):
        return False
    # a cycle in the registry would be a bug; treat it as off rather than recurse forever
    if key in seen:
        return False
    return all(_resolve(registry, choices, need, seen | {key}) for need in feature.requires)


def states(db: Session, business_id: int) -> dict[str, bool]:
    """Effective on/off for every registered feature of one salon."""
    choices = _own_choices(db, business_id)
    return {key: _resolve(REGISTRY, choices, key) for key in REGISTRY}


def is_enabled(db: Session, business_id: int, key: str) -> bool:
    return _resolve(REGISTRY, _own_choices(db, business_id), key)


def ensure_enabled(db: Session, business_id: int, key: str, locale: str | None) -> None:
    if not is_enabled(db, business_id, key):
        raise FeatureDisabled(key, locale)


def require_feature(key: str):
    """Router dependency: the caller's salon must have `key` on.

    Callers without a salon pass through - the endpoint's own checks answer them as before.
    """
    if key not in REGISTRY:
        raise ValueError(f"unregistered feature {key!r}")

    def _check(
        db: Session = Depends(deps.get_db),
        current_user: User = Depends(deps.get_current_user),
        locale: str = Depends(deps.get_locale),
    ) -> None:
        business_id = get_user_business_id(current_user, db)
        if business_id:
            ensure_enabled(db, business_id, key, locale)

    return _check


def set_enabled(db: Session, business_id: int, key: str, enabled: bool, locale: str | None) -> None:
    if key not in REGISTRY:
        raise HTTPException(status_code=404, detail=_("feature_unknown", locale))
    current = states(db, business_id)
    if enabled:
        missing = [need for need in REGISTRY[key].requires if not current.get(need)]
        if missing:
            raise HTTPException(status_code=409,
                                detail=_("feature_requires", locale).format(features=", ".join(missing)))
    else:
        dependents = [other for other, f in REGISTRY.items() if key in f.requires and current.get(other)]
        if dependents:
            raise HTTPException(status_code=409,
                                detail=_("feature_required_by", locale).format(features=", ".join(dependents)))
    row = db.get(BusinessFeature, (business_id, key))
    if row is None:
        db.add(BusinessFeature(business_id=business_id, key=key, enabled=enabled, config={}))
    else:
        row.enabled = enabled
