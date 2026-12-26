import pandas as pd
import pytest

from aegispay.channels import UnsafeChannel, confirm, review

NOW, BANK = "2025-03-10", "2025-03-08"


def contacts(*rows):
    d = pd.DataFrame([dict(zip(("contact_id", "channel", "value", "added_at", "verified_at"), r)) for r in rows]).assign(vendor_id="V")
    return d.assign(added_at=pd.to_datetime(d.added_at), verified_at=pd.to_datetime(d.verified_at))


def safe(*rows, bank=BANK):
    r = review(contacts(*rows), "V", NOW, bank)
    return list(r[r.safe].contact_id)


OLD = ("old", "PHONE", "1", "2023-01-01", "2023-01-02")


def test_attackers_new_phone_is_refused_and_the_old_one_offered():
    new = ("new", "PHONE", "2", "2025-03-07", None)
    assert safe(OLD, new) == ["old"]
    r = review(contacts(OLD, new), "V", NOW, BANK)
    assert confirm(r, "old")["safe"]
    with pytest.raises(UnsafeChannel, match="never verified"):
        confirm(r, "new")
    with pytest.raises(UnsafeChannel, match="not on record"):
        confirm(r, "invented")


def test_a_verified_but_fresh_contact_is_still_refused():
    assert safe(("new", "PHONE", "2", "2025-03-07", "2025-03-07")) == []


def test_waiting_does_not_make_the_attackers_contact_safe():
    """Two months later the contact is 'old', but it still appeared just before the bank change."""
    r = review(contacts(OLD, ("new", "PHONE", "2", "2025-03-07", "2025-03-07")), "V", "2025-05-10", BANK)
    assert list(r[r.safe].contact_id) == ["old"]


def test_an_outdated_number_is_not_offered_when_the_newer_one_is_safe():
    assert safe(OLD, ("new", "PHONE", "2", "2024-06-01", "2024-06-02")) == ["new"]


def test_future_contacts_and_verifications_are_invisible():
    assert safe(("a", "PHONE", "1", "2023-01-01", "2025-04-01"), ("b", "EMAIL", "2", "2025-04-01", "2025-04-01")) == []


def test_phone_is_offered_before_email():
    assert safe(("mail", "EMAIL", "x", "2020-01-01", "2020-01-02"), OLD) == ["old", "mail"]


def test_unknown_vendor_has_no_contacts():
    assert review(contacts(OLD), "SOMEONE", NOW).empty
