import pytest

from app.db import Database
from app.services import stats
from app.services.apps import AppsConfigError, parse_apps, slug_from_host


def test_parse_apps_validation():
    with pytest.raises(AppsConfigError):
        parse_apps({"apps": [{"slug": "Bad_Slug", "name": "x", "image": "i", "port": 80}]})
    with pytest.raises(AppsConfigError):
        parse_apps({"apps": [{"slug": "admin", "name": "x", "image": "i", "port": 80}]})
    with pytest.raises(AppsConfigError):
        parse_apps({"apps": [{"slug": "a", "name": "x", "image": "i", "port": 80}, {"slug": "a", "name": "y", "image": "i", "port": 81}]})
    with pytest.raises(AppsConfigError):
        parse_apps({"apps": [{"slug": "a", "name": "x", "image": "i", "port": 80, "volumes": ["/host:/data"]}]})
    specs = parse_apps({"apps": [{"slug": "a", "name": "x", "image": "i", "port": "80", "volumes": ["d:/data"]}]})
    assert specs[0].port == 80 and specs[0].access == "approved" and specs[0].read_only is True


def test_slug_from_host():
    assert slug_from_host("demo.example.com:443", "example.com") == "demo"
    assert slug_from_host("a.b.example.com", "example.com") is None
    assert slug_from_host("example.com", "example.com") is None
    assert slug_from_host("demo.other.com", "example.com") is None


def test_rollup_and_summary(tmp_path):
    db = Database(str(tmp_path / "s.db"))
    for i in range(5):
        stats.record_event(db, user_id=1, app_slug="demo", path=f"/p{i}", method="GET", ua="Mozilla")
    stats.record_event(db, user_id=2, app_slug="other", path="/", method="GET", ua="curl/8")
    stats.record_event(db, user_id=2, app_slug="other", path="/x.css", method="GET", ua="curl/8")  # ignored
    s = stats.summary(db, days=7)
    assert s["total_requests"] == 6 and s["dau"] == 2
    assert {a["slug"]: a["requests"] for a in s["per_app"]} == {"demo": 5, "other": 1}
    stats.rollup(db, retention_days=0)
    assert db.one("SELECT COUNT(*) AS n FROM usage_events")["n"] == 0
    s2 = stats.summary(db, days=7)
    assert s2["total_requests"] == 6  # preserved in usage_daily
    svg = stats.svg_bars(s2["days"], s2["requests_by_day"], title="t")
    assert svg.startswith("<svg") and "viz-bar" in svg
    assert "demo" in stats.svg_hbars(s2["per_app"], key="requests", label_key="slug", title="apps")
    assert "weekly digest" in stats.digest_text(db)
    assert "day,app,user_id,requests" in stats.usage_csv(db)
