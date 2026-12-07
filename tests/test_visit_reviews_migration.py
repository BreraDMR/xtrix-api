"""0132 adds review requests; rolling back refuses while clients' answers would be lost."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from app.db.models.visit_review import VisitReview
from tests.tenant_world import build_tenant


def test_rollback_keeps_answers_and_drops_an_unanswered_table(db, client, make_user, headers_for):
    a = build_tenant(client, make_user, headers_for, "Alpha", "+42070033")
    review = VisitReview(business_id=a["business"]["id"], client_id=a["client"]["id"], visit_id=a["visit"]["id"],
                         rating=4)
    db.add(review)
    db.commit()
    config = Config("alembic.ini")
    try:
        db.execute(text("UPDATE visit_reviews SET answered_at = now() WHERE id = :id"), {"id": review.id})
        db.commit()
        with pytest.raises(DBAPIError):
            command.downgrade(config, "0131_marketing_consent_events")
        db.execute(text("UPDATE visit_reviews SET answered_at = NULL"))
        db.commit()
        command.downgrade(config, "0131_marketing_consent_events")
        bind = db.get_bind()
        assert "visit_reviews" not in inspect(bind).get_table_names()
        assert "google_review_url" not in {c["name"] for c in inspect(bind).get_columns("notification_settings")}
    finally:
        db.rollback()
        command.upgrade(config, "head")
