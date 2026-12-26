"""Trusted-channel check: which phone or email is safe for confirming a bank change?

If an attacker changed the vendor's email yesterday, asking that email "is this your new account?" only gets
the attacker's yes. So a contact is safe only if it was verified and was already there well before the change.
A safe contact that was itself just replaced is still offered: calling the OLD number is how a takeover is found.

AegisPay only advises. It does not call or email anyone.
"""
import pandas as pd

from .features import CONTACT_DAYS, TRUST_DAYS


class UnsafeChannel(ValueError):
    """Confirmation through this contact proves nothing."""


def review(contacts, vendor_id, now, bank_changed_at=None):
    """Every contact of the vendor known at that moment, safest first, with the reason for each verdict."""
    now, days = pd.Timestamp(now), lambda n: pd.Timedelta(days=n)
    mine = contacts[(contacts.vendor_id == vendor_id) & (contacts.added_at <= now)].sort_values("added_at", kind="stable")
    limit = now - days(TRUST_DAYS)
    if bank_changed_at is not None and pd.notna(bank_changed_at):
        limit = min(limit, pd.Timestamp(bank_changed_at) - days(CONTACT_DAYS))
    rows = []
    for channel, group in mine.groupby("channel", sort=False):
        newer_is_safe = False
        for n, c in enumerate(reversed(list(group.itertuples()))):
            verified = pd.notna(c.verified_at) and c.verified_at <= now
            age = (now - c.added_at).days
            if not verified:
                safe, why = False, "never verified"
            elif c.added_at > limit:
                safe, why = False, f"changed only {age} days ago, too close to the bank change or this request"
            elif newer_is_safe:
                safe, why = False, "out of date: replaced by a newer contact that is safe"
            else:
                safe, why = True, f"verified and in use for {age} days" + ("" if n == 0 else ", before the recent change")
            newer_is_safe |= safe
            rows.append(dict(contact_id=getattr(c, "contact_id", c.Index), channel=channel, value=c.value, current=n == 0,
                             safe=safe, reason=why, age_days=age))
    out = pd.DataFrame(rows, columns=["contact_id", "channel", "value", "current", "safe", "reason", "age_days"])
    order = out.assign(phone=out.channel == "PHONE").sort_values(["safe", "phone", "age_days"], ascending=False).index   # a call is harder to fake
    return out.loc[order].reset_index(drop=True)


def confirm(reviewed, contact_id):
    """Accept a confirmation made through this contact, or refuse it with the reason."""
    row = reviewed[reviewed.contact_id == contact_id]
    if row.empty:
        raise UnsafeChannel("This contact is not on record for the vendor.")
    if not row.safe.iloc[0]:
        raise UnsafeChannel(f"{row.channel.iloc[0].title()} {row.value.iloc[0]} cannot be used: {row.reason.iloc[0]}.")
    return row.iloc[0].to_dict()
