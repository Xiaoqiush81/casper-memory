"""Optional chat adapters. Only locally paired private peers enter the home runtime."""
import os

from ..config import get_settings


def configured_bots():
    """Only the identities this installation can actually start."""
    if not get_settings().app_token or os.getenv("CASPER_BOTS_ENABLED") != "1":
        return {}
    result = {}
    for kind in ("telegram", "discord"):
        prefix = "CASPER_" + kind.upper()
        identity = os.getenv(prefix + "_ID", "")
        if identity.isdecimal() and os.getenv(prefix + "_TOKEN"):
            result[kind] = identity
    return result
