"""BulkGate's webhooks: a salon's own account (C7) and the platform's application (XT-1229)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core import bulkgate_reports
from app.db.models.business_channel_account import BusinessChannelAccount

router = APIRouter()


# before the salons' route: "platform" is not an account id
@router.get("/platform/{token}", include_in_schema=False)
def bulkgate_platform_report(token: str, request: Request, db: Session = Depends(deps.get_db)):
    if not bulkgate_reports.platform_token_matches(token):
        raise HTTPException(status_code=404, detail="Not Found")
    bulkgate_reports.handle_platform(db, dict(request.query_params))
    db.commit()
    return {"ok": True}


@router.get("/{channel_account_id}/{token}", include_in_schema=False)
def bulkgate_report(channel_account_id: int, token: str, request: Request, db: Session = Depends(deps.get_db)):
    account = db.get(BusinessChannelAccount, channel_account_id)
    if account is None or account.provider != "bulkgate" or not bulkgate_reports.token_matches(account.id, token):
        raise HTTPException(status_code=404, detail="Not Found")
    # BulkGate wants a quick 200, and a slow answer holds up its later reports
    bulkgate_reports.handle(db, account, dict(request.query_params))
    db.commit()
    return {"ok": True}
