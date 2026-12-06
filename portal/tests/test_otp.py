import pytest

from app.db import Database
from app.services import otp

KEY = "k" * 40


@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / "t.db"))


def test_issue_verify_consume(db):
    code = otp.issue(db, secret_key=KEY, identifier="a@b.c", purpose="login", ttl=600, cooldown=0, payload={"x": 1})
    assert len(code) == 6 and code.isdigit()
    assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code="000000", max_attempts=5) is None
    assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code=code, max_attempts=5) == {"x": 1}
    # consumed: cannot be replayed
    assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code=code, max_attempts=5) is None


def test_attempt_cap(db):
    code = otp.issue(db, secret_key=KEY, identifier="a@b.c", purpose="login", ttl=600, cooldown=0)
    for _ in range(3):
        assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code="111111", max_attempts=3) is None
    assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code=code, max_attempts=3) is None


def test_cooldown_and_supersede(db):
    c1 = otp.issue(db, secret_key=KEY, identifier="a@b.c", purpose="login", ttl=600, cooldown=60)
    with pytest.raises(otp.TooSoon):
        otp.issue(db, secret_key=KEY, identifier="a@b.c", purpose="login", ttl=600, cooldown=60)
    c2 = otp.issue(db, secret_key=KEY, identifier="a@b.c", purpose="login", ttl=600, cooldown=0)
    assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code=c1, max_attempts=5) is None
    assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code=c2, max_attempts=5) == {}


def test_expired(db):
    code = otp.issue(db, secret_key=KEY, identifier="a@b.c", purpose="login", ttl=-1, cooldown=0)
    assert otp.verify(db, secret_key=KEY, identifier="a@b.c", purpose="login", code=code, max_attempts=5) is None
    assert "not stored in clear" and db.one("SELECT code_hash FROM otp_codes")["code_hash"] != code
