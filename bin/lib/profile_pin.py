"""profile_pin: a launcher's pin on the vault profile (#260).

`scripts/make-vault-launcher.py --untrusted` writes ATHENA_PROFILE=untrusted-content
into the launcher's cleared environment (env -i). The vault's own
.athena/config.json can be missing, edited, or dropped by a sync, a checkout or a
conflict rename, and a vault received from someone else can ship without it, so the
pin is authoritative: restrict.restricted() and model_runner.read_llm_config() both
read it here, the file can only add to it, never take it away, and any other value
of ATHENA_PROFILE fails closed (treated as untrusted-content, with a reason).
"""
from __future__ import annotations

import os
from typing import Optional, Tuple

UNTRUSTED_CONTENT = "untrusted-content"
PIN_ENV = "ATHENA_PROFILE"


def pin() -> Tuple[Optional[str], Optional[str]]:
    """(profile, problem). (None, None) when no pin is set; (untrusted-content, None)
    for the pin; (untrusted-content, why) for any other value, including empty."""
    value = os.environ.get(PIN_ENV)
    if value is None:
        return None, None
    if value == UNTRUSTED_CONTENT:
        return UNTRUSTED_CONTENT, None
    return UNTRUSTED_CONTENT, (f"{PIN_ENV}={value[:40]!r} is not a known profile (only {UNTRUSTED_CONTENT!r}), "
                               f"so the vault is treated as {UNTRUSTED_CONTENT}")
