"""Stops somebody from guessing passwords again and again."""
import hashlib

from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.dispatch import receiver

MAX_WRONG_TRIES = 10
WAIT_SECONDS = 15 * 60
LOCKED_MESSAGE = "Too many wrong tries. Please wait 15 minutes, or reset your password."


def _key(request, username):
    address = request.META.get("REMOTE_ADDR", "") if request else ""
    text = f"{str(username or '').strip().casefold()}|{address}"
    return "wrong-login-" + hashlib.sha256(text.encode()).hexdigest()


def is_locked(request, username):
    return cache.get(_key(request, username), 0) >= MAX_WRONG_TRIES


class LoginLimitBackend:
    """Checked before the password, on every login page of the shop."""

    def authenticate(self, request, username=None, password=None, **credentials):
        if username and is_locked(request, username):
            raise PermissionDenied
        return None


@receiver(user_login_failed)
def count_wrong_try(sender, credentials, request=None, **kwargs):
    username = credentials.get("username")
    if not username or is_locked(request, username):
        return
    key = _key(request, username)
    if not cache.add(key, 1, WAIT_SECONDS):
        try:
            cache.incr(key)
        except ValueError:  # It expired a moment ago
            cache.set(key, 1, WAIT_SECONDS)


@receiver(user_logged_in)
def forget_wrong_tries(sender, request, user, **kwargs):
    cache.delete(_key(request, user.get_username()))
