import logging

from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import User
from django.shortcuts import redirect

from .verification import is_email_verified_user

logger = logging.getLogger(__name__)


class RegistrationAccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return False

    def login(self, request, user):
        if not is_email_verified_user(user):
            messages.error(request, "Verify your email before signing in.")
            raise ImmediateHttpResponse(redirect("login"))
        return super().login(request, user)


class RegistrationSocialAccountAdapter(DefaultSocialAccountAdapter):
    def is_open_for_signup(self, request, sociallogin):
        # New Google customers are welcome once Google has verified their email.
        return any(address.verified for address in getattr(sociallogin, "email_addresses", []))

    def can_authenticate_by_email(self, login, email):
        """Let Google open an existing account only when its owner proved the same email here."""
        users = list(User.objects.filter(email__iexact=email)[:2])
        return (
            len(users) == 1
            and not (users[0].is_staff or users[0].is_superuser)
            and EmailAddress.objects.filter(user=users[0], email__iexact=email, verified=True).exists()
        )

    def pre_social_login(self, request, sociallogin):
        if sociallogin.is_existing:
            return
        emails = [address.email for address in sociallogin.email_addresses if address.verified]
        if not emails:
            messages.error(request, "Google has not verified this email, so it can't be used here.")
            raise ImmediateHttpResponse(redirect("login"))
        for email in emails:
            if User.objects.filter(email__iexact=email).exists() or EmailAddress.objects.filter(email__iexact=email).exists():
                messages.error(request, "This email already has an account. Please log in with your password.")
                raise ImmediateHttpResponse(redirect("login"))

    def on_authentication_error(self, request, provider, error=None, exception=None, extra_context=None):
        """Go back to the login page with a clear message instead of a dead end."""
        reason = str(exception or error or "unknown")
        logger.warning("Google sign-in failed: %s", reason)
        if str(error) == "cancelled":
            text = "Google sign-in was cancelled."
        else:
            text = "Google sign-in did not finish. Please try again."
            if settings.DEBUG:
                text += f" Reason: {reason[:200]}"
        messages.error(request, text)
        raise ImmediateHttpResponse(redirect("login"))
