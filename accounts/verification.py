from allauth.account.models import EmailAddress

from .models import User_profile


def is_email_verified_user(user):
    profile = User_profile.objects.filter(user_id=user.pk).only("is_verified").first()
    if profile:
        return profile.is_verified
    return EmailAddress.objects.filter(user_id=user.pk, verified=True).exists()
