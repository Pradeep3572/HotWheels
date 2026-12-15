"""Validation helpers for authentic non-temporary Gmail addresses."""

import re

GMAIL_FORMAT_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})$")

DISPOSABLE_DOMAINS = {
    "10minutemail.com",
    "10minutemail.net",
    "burnermail.io",
    "dispostable.com",
    "dropmail.me",
    "emailondeck.com",
    "fakeinbox.com",
    "fakemail.net",
    "getairmail.com",
    "getnada.com",
    "guerrillamail.biz",
    "guerrillamail.com",
    "guerrillamail.de",
    "guerrillamail.info",
    "guerrillamail.net",
    "guerrillamail.org",
    "harakirimail.com",
    "inboxbear.com",
    "mailcatch.com",
    "maildrop.cc",
    "mailinator.com",
    "mailinator.net",
    "mailnesia.com",
    "mintemail.com",
    "mohmal.com",
    "mytemp.email",
    "sharklasers.com",
    "spam4.me",
    "spamgourmet.com",
    "temp-mail.io",
    "temp-mail.org",
    "tempail.com",
    "tempmail.com",
    "tempmail.dev",
    "tempmail.net",
    "tempmailo.com",
    "throwawaymail.com",
    "trashmail.com",
    "trashmail.net",
    "yopmail.com",
    "yopmail.fr",
    "yopmail.net",
}

SUSPICIOUS_LOCAL_TOKENS = (
    "tempmail",
    "temp_mail",
    "temp-mail",
    "throwaway",
    "disposable",
    "burner",
    "trashmail",
    "10min",
    "mailinator",
    "yopmail",
    "guerrilla",
    "fakemail",
    "spambox",
)


def canonical_gmail(email: str) -> str:
    """Return canonical Gmail address (dots stripped from local part)."""
    cleaned = email.strip().lower()
    if "@" not in cleaned:
        return cleaned
    local, domain = cleaned.split("@", 1)
    if domain == "gmail.com":
        local = local.replace(".", "")
    return f"{local}@{domain}"


def validate_non_temp_gmail(raw_email: str) -> tuple[bool, str, str]:
    """
    Validate that `raw_email` is a legitimate, non-temporary @gmail.com address.
    Returns (is_valid, normalized_email, error_message).
    """
    email = (raw_email or "").strip().lower()
    match = GMAIL_FORMAT_RE.match(email)
    if not match:
        return False, email, "Please enter a valid email address ending with @gmail.com."

    local, domain = email.split("@", 1)

    if domain in DISPOSABLE_DOMAINS or "temp" in domain or "trash" in domain:
        return (
            False,
            email,
            "Temporary or disposable email addresses are not allowed. Use a real @gmail.com account.",
        )

    if domain != "gmail.com":
        return False, email, "Buyers must sign in with a real @gmail.com address."

    if "+" in local:
        return (
            False,
            email,
            "Gmail '+' aliases (temporary sub-addresses) are not allowed. Enter your primary @gmail.com address.",
        )

    dot_free = local.replace(".", "")
    if len(dot_free) < 4:
        return False, email, "Please enter a valid primary @gmail.com address."

    if dot_free.isdigit():
        return False, email, "Numeric-only Gmail usernames are rejected as temporary/burner accounts."

    if local.count(".") > 3 or ".." in local or local.startswith(".") or local.endswith("."):
        return (
            False,
            email,
            "Suspicious dot-obfuscated Gmail address detected. Please use your regular @gmail.com address.",
        )

    for token in SUSPICIOUS_LOCAL_TOKENS:
        if token in dot_free:
            return (
                False,
                email,
                "Temporary or disposable email patterns are not allowed. Use a real @gmail.com account.",
            )

    if re.fullmatch(r"temp\d*", dot_free) or re.fullmatch(r"test\d*", dot_free):
        return (
            False,
            email,
            "Temporary or test Gmail addresses are not allowed. Use your personal @gmail.com account.",
        )

    return True, email, ""
