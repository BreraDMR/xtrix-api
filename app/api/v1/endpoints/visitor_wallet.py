"""The visitor's wallet: points, cashback and certificates in each salon."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api import deps, visitor_deps
from app.api.core import visitor_wallet
from app.api.private_routes import NoStoreRoute
from app.db.models.visitor_auth import VisitorSession
from app.schemas.visitor_wallet import VisitorWalletOut

router = APIRouter(route_class=NoStoreRoute)


@router.get("/wallet", response_model=VisitorWalletOut,
            summary="Points, cashback and certificates in each salon that gave this visitor the client card")
def read_wallet(
    session: VisitorSession = Depends(visitor_deps.get_visitor_session),
    db: Session = Depends(deps.get_db),
) -> VisitorWalletOut:
    return VisitorWalletOut(salons=visitor_wallet.wallet(db, session.account_id))
