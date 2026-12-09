from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit


class BrowserState(StrEnum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    ERROR = "ERROR"


class AuthState(StrEnum):
    UNKNOWN = "UNKNOWN"
    LOGIN_REQUIRED = "LOGIN_REQUIRED"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    VERIFYING = "VERIFYING"
    READY = "READY"
    EXPIRED = "EXPIRED"
    CHALLENGE_REQUIRED = "CHALLENGE_REQUIRED"


class AccessState(StrEnum):
    UNKNOWN = "UNKNOWN"
    AVAILABLE = "AVAILABLE"
    PAUSED = "PAUSED"
    ACCESS_RESTRICTED = "ACCESS_RESTRICTED"
    RATE_LIMITED = "RATE_LIMITED"


@dataclass(frozen=True)
class PageSignals:
    url: str
    selectors: frozenset[str] = frozenset()


def matches_signal(signal, page):
    path = urlsplit(page.url).path
    paths = signal.get("paths", ())
    selectors = signal.get("selectors", ())
    return bool(paths or selectors) and (
        (not paths or path in paths) and set(selectors) <= page.selectors
    )


def detect_auth(rules, page, previous=AuthState.UNKNOWN):
    if any(matches_signal(signal, page) for signal in rules.get("challenge", ())):
        return AuthState.CHALLENGE_REQUIRED
    if any(matches_signal(signal, page) for signal in rules.get("logged_out", ())):
        if previous in {AuthState.READY, AuthState.EXPIRED}:
            return AuthState.EXPIRED
        return AuthState.LOGIN_REQUIRED
    if any(matches_signal(signal, page) for signal in rules.get("logged_in", ())):
        return AuthState.READY
    return AuthState.UNKNOWN


def access_state(configured, runtime):
    if configured.get("paused"):
        return AccessState.PAUSED
    if runtime.get("paused_reason"):
        return AccessState.ACCESS_RESTRICTED
    if runtime.get("cooldown_until"):
        return AccessState.RATE_LIMITED
    return AccessState.UNKNOWN
