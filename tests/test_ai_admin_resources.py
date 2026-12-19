"""M4: the AI administrator offers only the times the online booking would - a full room or device counts too."""
from app.ai import chat_admin
from app.db.models.business import Business
from app.db.models.public_booking import PublicBookingSettings
from tests.test_public_booking_acceptance import _local_utc, _ok
from tests.test_public_booking_any_master import _two_masters
from tests.test_resources import _crm, _made, _resource


def test_a_time_when_the_room_is_taken_is_not_offered(client, make_user, headers_for, db):
    salon = _two_masters(client, make_user, headers_for, "Chatroom")
    noon, day = _local_utc(hour=12)
    business = db.query(Business).join(PublicBookingSettings, PublicBookingSettings.business_id == Business.id).filter(
        PublicBookingSettings.slug == salon["slug"]).one()

    def offered():
        db.expire_all()
        return {line.split()[0] for line in chat_admin._slots(db, business, salon["service"]["id"], day).splitlines()}

    _made(_resource(client, salon))
    assert "12:00" in offered()
    _ok(_crm(client, salon, noon, salon["owner"].id, "+420700600021"), "owner at noon")
    # the employee is free at noon, the only room is not
    times = offered()
    assert "12:00" not in times and "14:00" in times
