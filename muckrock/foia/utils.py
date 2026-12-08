"""Utils for FOIA app"""

# Standard Library
import os

# MuckRock
from muckrock.foia.constants import AGENCY_USER_MESSAGE, BLOCKED_FROM_FILING_MESSAGE


def sanitize_surrogates(text):
    """Remove surrogate characters that cannot be encoded in UTF-8.

    Surrogates (U+D800 to U+DFFF) are invalid in UTF-8 and cause
    UnicodeEncodeError when trying to encode strings containing them.
    """
    if not text:
        return text
    return text.encode("utf-8", "replace").decode("utf-8")


def file_name_trim(name):
    """
    Total name cannot be longer than 255, but we limit the base name to 100
    to give room for the directory and because that's plenty long
    """
    max_len = 100
    if len(name) > max_len:
        base, ext = os.path.splitext(name)
        if len(ext) > max_len:
            # if someone give us a large extension just cut part of it off
            name = name[:max_len]
        else:
            # otherwise truncate the base and put the extension back on
            name = base[: max_len - len(ext)] + ext
    return name


def filing_blocked_message(user):
    """The message for a user denied foia.add_foiarequest"""
    if user.profile.is_agency_user:
        return AGENCY_USER_MESSAGE
    return BLOCKED_FROM_FILING_MESSAGE
