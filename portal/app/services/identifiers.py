"""Classify and normalise a tester-supplied identifier: an email address or a phone number.

Every failure carries a *user-facing* message so the form can prompt precisely.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import phonenumbers
from email_validator import EmailNotValidError, validate_email
from phonenumbers import NumberParseException, PhoneNumberType

Kind = Literal["email", "phone"]

PHONEISH = re.compile(r"^[\s()+\-.\d]+$")
EXAMPLES = {"IN": "+91 98765 43210", "US": "+1 415 555 0132", "GB": "+44 7700 900123", "AE": "+971 50 123 4567",
            "SG": "+65 8123 4567", "AU": "+61 412 345 678", "DE": "+49 151 23456789"}


class InvalidIdentifier(ValueError):
    def __init__(self, message: str, kind: Kind | None = None):
        super().__init__(message)
        self.message = message
        self.kind = kind


@dataclass(frozen=True)
class Identifier:
    kind: Kind
    value: str          # canonical: lower-cased email, or E.164 phone (+919876543210)

    @property
    def display(self) -> str:
        if self.kind == "phone":
            try:
                return phonenumbers.format_number(phonenumbers.parse(self.value), phonenumbers.PhoneNumberFormat.INTERNATIONAL)
            except NumberParseException:  # pragma: no cover
                return self.value
        return self.value

    @property
    def masked(self) -> str:
        """Partially hidden form for neutral messages, e.g. j***@example.com or +91 ******3210."""
        if self.kind == "email":
            local, _, domain = self.value.partition("@")
            return (local[0] + "***@" + domain) if local else self.value
        return self.value[:3] + " ******" + self.value[-4:]


def example_phone(region: str) -> str:
    return EXAMPLES.get(region.upper(), "+1 415 555 0132")


def clean_text(raw: str, limit: int) -> str:
    """Single-line, printable text: collapses whitespace and drops control characters (names end up in
    email subjects and HTTP headers)."""
    s = "".join(ch if ch.isprintable() else " " for ch in (raw or ""))
    return " ".join(s.split())[:limit]


def classify(raw: str, default_region: str = "IN", expect: Kind | None = None) -> Identifier:
    """Return a canonical Identifier or raise InvalidIdentifier with a helpful message.
    `expect` tailors the prompts to the field the person typed into (WhatsApp number or email)."""
    s = (raw or "").strip()
    ex = example_phone(default_region)
    if len(s) > 254:
        raise InvalidIdentifier("That's too long. Check it and try again.", expect)
    if not s:
        if expect == "phone":
            raise InvalidIdentifier(f"Enter your WhatsApp number with country code, e.g. {ex}.", "phone")
        if expect == "email":
            raise InvalidIdentifier("Enter your email address, e.g. name@example.com.", "email")
        raise InvalidIdentifier("Enter your email address or WhatsApp mobile number.")
    if expect == "email" and "@" not in s:
        raise InvalidIdentifier("That doesn't look like an email address. Example: name@example.com", "email")
    if expect == "phone" and "@" in s:
        raise InvalidIdentifier(f"That looks like an email address. Enter a WhatsApp number here, e.g. {ex}.", "phone")

    if "@" in s:
        try:
            info = validate_email(s, check_deliverability=False)
        except EmailNotValidError:
            raise InvalidIdentifier("That doesn't look like a valid email address. Example: name@example.com", "email")
        return Identifier("email", info.normalized.lower())

    if PHONEISH.match(s):
        digits = re.sub(r"\D", "", s)
        if len(digits) < 6:
            raise InvalidIdentifier(f"That phone number is too short. Include your country code, e.g. {ex}.", "phone")
        try:
            num = phonenumbers.parse(s, default_region.upper())
        except NumberParseException:
            raise InvalidIdentifier(f"That doesn't look like a valid phone number. Include your country code, e.g. {ex}.", "phone")
        if not phonenumbers.is_valid_number(num):
            if not s.startswith("+"):
                raise InvalidIdentifier(
                    f"We couldn't recognise that number. Add your country code with a leading +, e.g. {ex}.", "phone")
            raise InvalidIdentifier(f"That phone number isn't valid. Check the digits, e.g. {ex}.", "phone")
        ntype = phonenumbers.number_type(num)
        if ntype not in (PhoneNumberType.MOBILE, PhoneNumberType.FIXED_LINE_OR_MOBILE):
            raise InvalidIdentifier("Please use a mobile number that can receive WhatsApp messages.", "phone")
        return Identifier("phone", phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164))

    raise InvalidIdentifier(
        f"Enter either an email address (name@example.com) or a mobile number with country code ({ex}).")


def classify_optional(raw: str, default_region: str = "IN") -> Identifier | None:
    if not (raw or "").strip():
        return None
    return classify(raw, default_region)
