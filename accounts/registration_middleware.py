from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect

from .verification import is_email_verified_user


class VerifiedAccountMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated and not (user.is_staff or user.is_superuser):
            if not is_email_verified_user(user):
                logout(request)
                messages.error(request, "Verify your email before using your account.")
                if request.path_info != "/login/":
                    return redirect("login")

        return self.get_response(request)


class LocalAddressMiddleware:
    """While developing, move localhost to 127.0.0.1: Google sign-in is registered only for that address."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host, _, port = request.get_host().partition(":")
        if settings.DEBUG and host == "localhost" and request.method == "GET":
            return redirect(f"http://127.0.0.1{':' + port if port else ''}{request.get_full_path()}")
        return self.get_response(request)
