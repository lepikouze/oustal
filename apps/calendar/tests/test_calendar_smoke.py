from cal_kit import APP, cal  # noqa: F401


def test_pages_render(cal):
    for view in ("day", "week", "month", "schedule"):
        r = cal.client.get(APP + f"/?view={view}&d=2026-11-28")
        assert r.status_code == 200, (view, r.text[-3000:])
    eid = cal.create(title="Dentiste")
    assert cal.client.get(APP + f"/e/{eid}").status_code == 200
    assert cal.client.get(APP + f"/e/{eid}?panel=1").status_code == 200
    assert cal.client.get(APP + f"/e/{eid}/edit?panel=1").status_code == 200
    assert cal.client.get(APP + "/new?panel=1").status_code == 200
    assert cal.client.get(APP + "/settings").status_code == 200
    assert cal.client.get(APP + "/search?q=dent").status_code == 200
    assert "Dentiste" in cal.client.get(APP + "/?view=week&d=2026-12-03").text
