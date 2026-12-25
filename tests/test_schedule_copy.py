"""XT-1172: copy a day of the weekly schedule to other days, or the whole week to other masters, in one call."""
from tests.test_role_schedules_w56 import _ok, _role, salon  # noqa: F401


def _window(client, h, specialist_id, weekday, start, end):
    return _ok(client.post("/schedules/work", json={"specialist_id": specialist_id, "weekday": weekday,
                                                   "start_time": start, "end_time": end}, headers=h))


def _week(client, h, specialist_id):
    rows = _ok(client.get("/schedules/work", params={"specialist_id": specialist_id}, headers=h))
    return sorted((r["weekday"], r["start_time"][:5], r["end_time"][:5]) for r in rows)


def test_a_day_goes_to_the_chosen_days_and_replaces_them(client, salon):  # noqa: F811
    h, owner = salon["h"], salon["owner"].id
    _window(client, h, owner, 0, "09:00", "13:00")
    _window(client, h, owner, 0, "14:00", "18:00")
    _window(client, h, owner, 1, "10:00", "12:00")
    copied = _ok(client.post("/schedules/work/copy", json={
        "from_specialist_id": owner, "from_weekday": 0, "to_weekdays": [1, 2, 3, 4]}, headers=h))
    assert copied["copied"] == 8
    week = _week(client, h, owner)
    assert week == sorted([(d, "09:00", "13:00") for d in range(5)] + [(d, "14:00", "18:00") for d in range(5)])


def test_the_week_goes_to_another_master(client, salon):  # noqa: F811
    h, owner, master = salon["h"], salon["owner"].id, salon["master_id"]
    _window(client, h, owner, 0, "09:00", "18:00")
    _window(client, h, owner, 4, "09:00", "15:00")
    _window(client, h, master, 6, "10:00", "14:00")
    _ok(client.post("/schedules/work/copy", json={"from_specialist_id": owner, "to_specialist_ids": [master]}, headers=h))
    # the whole week is replaced: Sunday becomes a day off as in the source
    assert _week(client, h, master) == [(0, "09:00", "18:00"), (4, "09:00", "15:00")]
    assert _week(client, h, owner) == [(0, "09:00", "18:00"), (4, "09:00", "15:00")]


def test_copying_needs_edit_rights_on_the_targets(client, salon):  # noqa: F811
    _role(client, salon, "master")
    master = salon["master_id"]
    refused = client.post("/schedules/work/copy", json={
        "from_specialist_id": master, "from_weekday": 0, "to_weekdays": [1]}, headers=salon["kh"])
    assert refused.status_code == 403, refused.text
    stranger = client.post("/schedules/work/copy", json={
        "from_specialist_id": salon["owner"].id, "to_specialist_ids": [salon["stranger_id"]]}, headers=salon["h"])
    assert stranger.status_code == 403, stranger.text


def test_a_day_copy_needs_target_days(client, salon):  # noqa: F811
    response = client.post("/schedules/work/copy", json={
        "from_specialist_id": salon["owner"].id, "from_weekday": 0, "to_weekdays": []}, headers=salon["h"])
    assert response.status_code == 422, response.text
