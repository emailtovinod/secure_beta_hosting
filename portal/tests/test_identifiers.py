import pytest

from app.services.identifiers import InvalidIdentifier, classify


def test_email_normalised():
    assert classify("  Name@Example.COM ").value == "name@example.com"
    assert classify("name@example.com").kind == "email"


def test_bad_email_prompt():
    with pytest.raises(InvalidIdentifier) as e:
        classify("name@")
    assert "valid email" in e.value.message and e.value.kind == "email"


def test_phone_e164_with_region():
    i = classify("98765 43210", "IN")
    assert i.kind == "phone" and i.value == "+919876543210"
    assert classify("+91 98765 43210").value == "+919876543210"
    assert classify("+1 (415) 555-0132", "IN").value == "+14155550132"


def test_phone_prompts():
    with pytest.raises(InvalidIdentifier) as e:
        classify("12345", "IN")
    assert "too short" in e.value.message
    with pytest.raises(InvalidIdentifier) as e:
        classify("+91 12345 6789", "IN")
    assert "isn't valid" in e.value.message
    with pytest.raises(InvalidIdentifier) as e:
        classify("hello world")
    assert "either an email" in e.value.message


def test_masked_display():
    assert classify("john@example.com").masked == "j***@example.com"
    assert classify("+919876543210").masked.endswith("3210")
    assert classify("+919876543210").display == "+91 98765 43210"
