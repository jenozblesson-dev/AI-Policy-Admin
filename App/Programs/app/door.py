"""What the doors for other tools share. A door is not for people: no sign-in opens it, only a key of its own.

A key is made new at each start by whoever starts the tools, and comes from the environment. It is never saved, shown or logged. Without a key, each address answers the same as with a wrong one.
"""
import hmac
import os

SHORTEST_KEY = 20  # characters


def is_long_enough(key):
    return len(key or "") >= SHORTEST_KEY


def key_from_the_environment(name):
    """It is taken out of the environment, so that no program that this tool starts gets it. None when it is missing or too short."""
    key = os.environ.pop(name, "")
    return key if is_long_enough(key) else None


def fits(request, key):
    given = request.headers.get("Authorization", "").encode("latin-1", "replace")
    return bool(key) and hmac.compare_digest(given, f"Bearer {key}".encode())
