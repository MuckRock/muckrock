"""Send duplex letters through MailmanAPI."""

# Django
from django.conf import settings

# Standard Library
from base64 import b64encode

# Third Party
import requests

SERVICES = {
    None: "first_class",
    "": "first_class",
    "certified": "certified",
    "certified_return_receipt": "certified_err",
}


class Refused(Exception):
    """The letter needs staff attention."""


class Unconfirmed(Exception):
    """Retry the same submission before asking staff to check its status."""


def mode_for(comm, amount, certified, force):
    """Staff can explicitly choose Lob from a manual mail task."""
    if force or comm.category == "p" or amount or certified not in SERVICES:
        return None
    if settings.MAILMANAPI_KEY and settings.MAILMANAPI_MODE in ("overflow", "all"):
        return settings.MAILMANAPI_MODE
    return None


def _address(address):
    """Keep the agency and attention overrides from Address.lob_format."""
    return {
        ("organization" if key == "company" else key.removeprefix("address_")): value
        for key, value in address.items()
        if value
    }


def create_letter(comm_id, sender, recipient, pdf, certified):
    """Submit a prepared letter, returning the accepted mailpiece."""
    if not settings.MAILMANAPI_KEY:
        raise Refused(f"Check MailmanAPI for muckrock-{comm_id} before resending.")
    if len(pdf) > 10 * 1024 * 1024:
        raise Refused("The PDF exceeds MailmanAPI's 10 MiB limit.")
    reference = f"muckrock-{comm_id}"
    try:
        response = requests.post(
            "https://mailmanapi.com/v1/mail",
            headers={
                "Authorization": f"Bearer {settings.MAILMANAPI_KEY}",
                "Idempotency-Key": reference,
            },
            json={
                "product": "letter",
                "service": SERVICES[certified],
                "from": _address(sender),
                "to": _address(recipient),
                "document": {"pdf_base64": b64encode(pdf).decode("ascii")},
                "options": {"duplex": True},
                "reference": reference,
                "send": True,
                "hold_on_warning": True,
                "max_total_cents": 3000,
            },
            timeout=(10, 120),
            allow_redirects=False,
        )
        piece = response.json()
    except requests.exceptions.JSONDecodeError:
        if 400 <= response.status_code < 500:
            raise Refused(f"MailmanAPI HTTP {response.status_code}") from None
        raise Unconfirmed("Invalid MailmanAPI response.") from None
    except requests.RequestException:
        raise Unconfirmed("No valid response from MailmanAPI.") from None

    if not isinstance(piece, dict):
        piece = {}
    if response.status_code not in (200, 201):
        error = piece.get("error") or {}
        reason = f"HTTP {response.status_code}"
        if isinstance(error, dict) and error.get("message"):
            reason = f"{error.get('code', reason)}: {error['message']}"
        if response.status_code >= 500:
            raise Unconfirmed(reason)
        raise Refused(reason)

    if piece.get("state") in ("draft", "canceled", "failed", "refunded", "returned"):
        raise Refused(f"MailmanAPI returned a {piece['state']} letter.")
    if not piece.get("id") or piece.get("state") not in (
        "paid",
        "screening",
        "review",
        "submitted",
        "printed",
        "mailed",
        "in_transit",
        "delivered",
        "receipt_ready",
    ):
        raise Unconfirmed("Invalid MailmanAPI letter ID or status.")
    return piece
