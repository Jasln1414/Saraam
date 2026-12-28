import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login as auth_login
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from allauth.account.models import EmailAddress

from accounts.login_limit import LOCKED_MESSAGE, is_locked
from accounts.models import Customer, PendingRegistration, User_profile
from cart_app.models import Wallet
from accounts.verification import is_email_verified_user


logger = logging.getLogger(__name__)


def _validate_registration_password(password, user=None):
    if len(password) < 6:
        raise ValidationError("The password should be at least 6 characters.")
    if not any(character.isupper() for character in password):
        raise ValidationError("Password must contain at least one uppercase letter.")
    if not any(character.islower() for character in password):
        raise ValidationError("Password must contain at least one lowercase letter.")
    if not any(character.isdigit() for character in password):
        raise ValidationError("Password must contain at least one digit.")
    validate_password(password, user=user)


def _validate_registration_username(username):
    if not username or len(username) > 150:
        raise ValidationError("Enter a valid username.")
    for validator in User._meta.get_field("username").validators:
        validator(username)


@require_POST
def validate_register(request):
    field_name = request.POST.get("field_name", "")
    field_value = request.POST.get("field_value", "")
    error = ""

    try:
        if field_name in ("f_name", "l_name"):
            if len(field_value) < 2 or not field_value.isalpha():
                raise ValidationError("Name must contain at least two letters.")
        elif field_name == "username":
            username = field_value.strip()
            _validate_registration_username(username)
            if User.objects.filter(username=username).exists() or (
                PendingRegistration.objects.filter(username=username).exists()
            ):
                raise ValidationError("These registration details cannot be used.")
        elif field_name == "email":
            normalized_email = field_value.strip().casefold()
            validate_email(normalized_email)
            if (
                User.objects.filter(email__iexact=normalized_email).exists()
                or EmailAddress.objects.filter(
                    email__iexact=normalized_email
                ).exists()
                or PendingRegistration.objects.filter(
                    normalized_email=normalized_email
                ).exists()
            ):
                raise ValidationError("These registration details cannot be used.")
        elif field_name == "pass1":
            _validate_registration_password(field_value)
        else:
            raise ValidationError("Invalid registration field.")
    except ValidationError as exc:
        error = ", ".join(exc.messages)

    return JsonResponse({"valid": not error, "error": error})


def _registration_otp_digest(registration_id, generation, otp):
    payload = f"registration:{registration_id}:{generation}:{otp}".encode("utf-8")
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()


def _issue_registration_otp(pending, now):
    otp = f"{secrets.randbelow(1_000_000):06d}"
    pending.otp_send_count += 1
    pending.otp_attempts = 0
    pending.otp_digest = _registration_otp_digest(
        pending.pk,
        pending.otp_send_count,
        otp,
    )
    pending.otp_expires_at = now + timedelta(
        seconds=settings.REGISTRATION_OTP_EXPIRY_SECONDS
    )
    pending.otp_last_sent_at = now
    pending.status = PendingRegistration.Status.PENDING
    pending.save(
        update_fields=[
            "otp_send_count",
            "otp_attempts",
            "otp_digest",
            "otp_expires_at",
            "otp_last_sent_at",
            "status",
            "updated_at",
        ]
    )
    return otp, pending.otp_digest


def _deliver_registration_otp(pending_id, email, otp, digest):
    stage = "configuration"
    try:
        if not settings.EMAIL_HOST or not settings.EMAIL_HOST_USER:
            raise RuntimeError("Email delivery is not configured.")
        stage = "template"
        message = render_to_string(
            "emails/registration_otp.txt",
            {
                "otp": otp,
                "expiry_minutes": max(
                    1, settings.REGISTRATION_OTP_EXPIRY_SECONDS // 60
                ),
            },
        )
        stage = "send"
        sent = send_mail(
            subject="Your SARAAM email verification code",
            message=message,
            from_email=settings.EMAIL_HOST_USER,
            recipient_list=[email],
            fail_silently=False,
        )
        stage = "send result"
        if sent != 1:
            raise RuntimeError("Email backend did not accept the message.")
    except Exception as exc:
        with transaction.atomic():
            pending = PendingRegistration.objects.select_for_update().filter(
                pk=pending_id
            ).first()
            if pending and hmac.compare_digest(pending.otp_digest, digest):
                pending.otp_digest = ""
                pending.otp_expires_at = None
                pending.status = PendingRegistration.Status.EMAIL_FAILED
                pending.save(
                    update_fields=[
                        "otp_digest",
                        "otp_expires_at",
                        "status",
                        "updated_at",
                    ]
                )
        logger.warning(
            "Registration verification email delivery failed at %s (%s).",
            stage,
            type(exc).__name__,
        )
        return False
    return True


@never_cache
@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("index")
    if request.method == "GET":
        return render(
            request,
            "register.html",
            {"form_data": request.session.get("form_data", {})},
        )

    first_name = request.POST.get("f_name", "").strip()
    last_name = request.POST.get("l_name", "").strip()
    username = request.POST.get("username", "").strip()
    normalized_email = request.POST.get("email", "").strip().casefold()
    password1 = request.POST.get("pass1", "")
    password2 = request.POST.get("pass2", "")
    referral_code = (
        request.POST.get("referral_code", "").strip()
        or request.GET.get("ref", "").strip()
    )

    if not all(
        [first_name, last_name, username, normalized_email, password1, password2]
    ):
        return JsonResponse(
            {"success": False, "message": "Please fill in all required fields."}
        )
    if len(first_name) < 2 or not first_name.isalpha():
        return JsonResponse(
            {"success": False, "message": "Enter a valid first name."}
        )
    if len(last_name) < 2 or not last_name.isalpha():
        return JsonResponse(
            {"success": False, "message": "Enter a valid last name."}
        )
    if len(first_name) > 150 or len(last_name) > 150:
        return JsonResponse(
            {"success": False, "message": "Enter valid registration details."}
        )
    try:
        _validate_registration_username(username)
    except ValidationError:
        return JsonResponse({"success": False, "message": "Enter a valid username."})
    try:
        validate_email(normalized_email)
    except ValidationError:
        return JsonResponse({"success": False, "message": "Enter a valid email."})
    if password1 != password2:
        return JsonResponse(
            {"success": False, "message": "The passwords do not match."}
        )
    try:
        _validate_registration_password(
            password1,
            user=User(
                username=username,
                first_name=first_name,
                last_name=last_name,
                email=normalized_email,
            ),
        )
    except ValidationError as exc:
        return JsonResponse(
            {"success": False, "message": ", ".join(exc.messages)}
        )
    if referral_code and not Customer.objects.filter(
        referral_code=referral_code
    ).exists():
        return JsonResponse({"success": False, "message": "Invalid referral code."})
    if (
        User.objects.filter(username=username).exists()
        or User.objects.filter(email__iexact=normalized_email).exists()
        or EmailAddress.objects.filter(email__iexact=normalized_email).exists()
    ):
        return JsonResponse(
            {
                "success": False,
                "message": "Unable to create an account with those details.",
            }
        )

    now = timezone.now()
    try:
        with transaction.atomic():
            pending = (
                PendingRegistration.objects.select_for_update()
                .filter(normalized_email=normalized_email)
                .first()
            )
            if pending:
                if (
                    pending.status == PendingRegistration.Status.COMPLETED
                    or pending.registration_expires_at > now
                ):
                    return JsonResponse(
                        {
                            "success": False,
                            "message": (
                                "Unable to create an account with those details."
                            ),
                        }
                    )
                if (
                    PendingRegistration.objects.filter(username=username)
                    .exclude(pk=pending.pk)
                    .exists()
                ):
                    return JsonResponse(
                        {
                            "success": False,
                            "message": (
                                "Unable to create an account with those details."
                            ),
                        }
                    )
                pending.username = username
                pending.first_name = first_name
                pending.last_name = last_name
                pending.password_hash = make_password(password1)
                pending.referral_code = referral_code
                pending.otp_digest = ""
                pending.otp_expires_at = None
                pending.otp_attempts = 0
                pending.otp_send_count = 0
                pending.otp_last_sent_at = None
                pending.registration_expires_at = now + timedelta(
                    seconds=settings.PENDING_REGISTRATION_EXPIRY_SECONDS
                )
                pending.status = PendingRegistration.Status.PENDING
                pending.user = None
                pending.verified_at = None
                pending.save()
            else:
                pending = PendingRegistration.objects.create(
                    username=username,
                    normalized_email=normalized_email,
                    first_name=first_name,
                    last_name=last_name,
                    password_hash=make_password(password1),
                    referral_code=referral_code,
                    registration_expires_at=now
                    + timedelta(
                        seconds=settings.PENDING_REGISTRATION_EXPIRY_SECONDS
                    ),
                )
            otp, digest = _issue_registration_otp(pending, now)
            request.session["pending_registration_id"] = pending.pk
    except IntegrityError:
        return JsonResponse(
            {
                "success": False,
                "message": "Unable to create an account with those details.",
            }
        )

    if not _deliver_registration_otp(
        pending.pk,
        pending.normalized_email,
        otp,
        digest,
    ):
        messages.error(
            request,
            "We could not send the verification email. Please use resend to try again.",
        )
        return JsonResponse(
            {
                "success": False,
                "pending": True,
                "message": "We could not send the verification email.",
                "redirect_url": reverse("my_otp"),
            }
        )

    return JsonResponse(
        {
            "success": True,
            "message": "A verification code was sent to your email.",
            "redirect_url": reverse("my_otp"),
        }
    )


def _verify_pending_registration(pending_id, entered_otp):
    with transaction.atomic():
        pending = (
            PendingRegistration.objects.select_for_update()
            .filter(pk=pending_id)
            .first()
        )
        if not pending or pending.status == PendingRegistration.Status.COMPLETED:
            return None, "used"
        now = timezone.now()
        if pending.registration_expires_at <= now:
            pending.status = PendingRegistration.Status.EXPIRED
            pending.otp_digest = ""
            pending.otp_expires_at = None
            pending.save(
                update_fields=[
                    "status",
                    "otp_digest",
                    "otp_expires_at",
                    "updated_at",
                ]
            )
            return None, "expired"
        if pending.status == PendingRegistration.Status.LOCKED:
            return None, "locked"
        if (
            pending.status != PendingRegistration.Status.PENDING
            or not pending.otp_digest
            or not pending.otp_expires_at
            or pending.otp_expires_at <= now
        ):
            pending.status = PendingRegistration.Status.EXPIRED
            pending.otp_digest = ""
            pending.otp_expires_at = None
            pending.save(
                update_fields=[
                    "status",
                    "otp_digest",
                    "otp_expires_at",
                    "updated_at",
                ]
            )
            return None, "expired"

        expected_digest = _registration_otp_digest(
            pending.pk,
            pending.otp_send_count,
            entered_otp,
        )
        if not hmac.compare_digest(expected_digest, pending.otp_digest):
            pending.otp_attempts += 1
            if pending.otp_attempts >= settings.REGISTRATION_OTP_MAX_ATTEMPTS:
                pending.status = PendingRegistration.Status.LOCKED
            pending.save(update_fields=["otp_attempts", "status", "updated_at"])
            return None, (
                "locked"
                if pending.status == PendingRegistration.Status.LOCKED
                else "invalid"
            )

        if (
            User.objects.filter(username=pending.username).exists()
            or User.objects.filter(
                email__iexact=pending.normalized_email
            ).exists()
            or EmailAddress.objects.filter(
                email__iexact=pending.normalized_email
            ).exists()
        ):
            pending.status = PendingRegistration.Status.LOCKED
            pending.otp_digest = ""
            pending.otp_expires_at = None
            pending.save(
                update_fields=[
                    "status",
                    "otp_digest",
                    "otp_expires_at",
                    "updated_at",
                ]
            )
            return None, "conflict"

        user = User(
            username=pending.username,
            email=pending.normalized_email,
            first_name=pending.first_name,
            last_name=pending.last_name,
            is_active=True,
            password=pending.password_hash,
        )
        user.save()
        User_profile.objects.create(user=user, is_verified=True)
        EmailAddress.objects.create(
            user=user,
            email=pending.normalized_email,
            primary=True,
            verified=True,
        )

        if pending.referral_code:
            referrer = (
                Customer.objects.select_for_update()
                .filter(referral_code=pending.referral_code)
                .first()
            )
            if referrer and referrer.user_id != user.pk:
                wallet = (
                    Wallet.objects.select_for_update()
                    .filter(user_id=referrer.user_id)
                    .first()
                )
                if wallet:
                    wallet.balance = F("balance") + 100
                    wallet.save(update_fields=["balance"])
                    Customer.objects.filter(pk=referrer.pk).update(
                        referral_count=F("referral_count") + 1
                    )

        pending.status = PendingRegistration.Status.COMPLETED
        pending.user = user
        pending.otp_digest = ""
        pending.otp_expires_at = None
        pending.password_hash = ""
        pending.verified_at = now
        pending.save(
            update_fields=[
                "status",
                "user",
                "otp_digest",
                "otp_expires_at",
                "password_hash",
                "verified_at",
                "updated_at",
            ]
        )
        return user, None


@never_cache
@require_http_methods(["GET", "POST"])
def otp(request):
    if request.user.is_authenticated:
        return redirect("index")

    pending_id = request.session.get("pending_registration_id")
    pending = PendingRegistration.objects.filter(pk=pending_id).first()
    if not pending:
        request.session.pop("pending_registration_id", None)
        messages.error(
            request,
            "Your registration session expired. Please register again.",
        )
        return redirect("register")

    if request.method == "POST":
        entered_otp = request.POST.get("otp", "")
        if not re.fullmatch(r"[0-9]{6}", entered_otp):
            messages.error(request, "Enter the six-digit verification code.")
            return redirect("my_otp")
        try:
            user, error = _verify_pending_registration(pending.pk, entered_otp)
        except IntegrityError:
            messages.error(
                request,
                "Unable to complete registration. Please sign in or reset your password.",
            )
            return redirect("my_otp")
        if error:
            error_messages = {
                "used": "This verification request is no longer available.",
                "expired": "The code expired. Request a new code.",
                "locked": "Too many attempts. Start registration again later.",
                "conflict": (
                    "Unable to complete registration. Please sign in or reset your password."
                ),
                "invalid": "The verification code is incorrect.",
            }
            messages.error(request, error_messages[error])
            return redirect("my_otp")

        request.session.pop("pending_registration_id", None)
        messages.success(request, "Your email is verified and your account is ready.")
        auth_login(
            request,
            user,
            backend="django.contrib.auth.backends.ModelBackend",
        )
        return redirect("index")

    return render(
        request,
        "otp.html",
        {
            "email": pending.normalized_email,
            "otp_expiry_minutes": max(
                1, settings.REGISTRATION_OTP_EXPIRY_SECONDS // 60
            ),
            "resend_cooldown_seconds": (
                settings.REGISTRATION_OTP_RESEND_COOLDOWN_SECONDS
            ),
        },
    )


@never_cache
@require_POST
def resend_otp(request):
    pending_id = request.session.get("pending_registration_id")
    if not pending_id:
        messages.error(
            request,
            "Your registration session expired. Please register again.",
        )
        return redirect("register")

    now = timezone.now()
    with transaction.atomic():
        pending = (
            PendingRegistration.objects.select_for_update()
            .filter(pk=pending_id)
            .first()
        )
        if not pending or pending.status == PendingRegistration.Status.COMPLETED:
            messages.error(request, "This registration cannot receive another code.")
            return redirect("register")
        if pending.registration_expires_at <= now:
            pending.status = PendingRegistration.Status.EXPIRED
            pending.otp_digest = ""
            pending.otp_expires_at = None
            pending.save(
                update_fields=[
                    "status",
                    "otp_digest",
                    "otp_expires_at",
                    "updated_at",
                ]
            )
            messages.error(request, "Your registration expired. Please register again.")
            return redirect("register")
        if pending.status == PendingRegistration.Status.LOCKED:
            messages.error(request, "Too many attempts. Start registration again later.")
            return redirect("my_otp")
        if pending.otp_last_sent_at and (
            now - pending.otp_last_sent_at
        ).total_seconds() < settings.REGISTRATION_OTP_RESEND_COOLDOWN_SECONDS:
            messages.error(request, "Please wait before requesting another code.")
            return redirect("my_otp")
        if pending.otp_send_count >= settings.REGISTRATION_OTP_MAX_SENDS:
            messages.error(request, "The maximum number of code requests was reached.")
            return redirect("my_otp")
        otp, digest = _issue_registration_otp(pending, now)
        pending_id = pending.pk
        email = pending.normalized_email

    if not _deliver_registration_otp(pending_id, email, otp, digest):
        messages.error(
            request,
            "We could not send the verification email. Please try again later.",
        )
        return redirect("my_otp")

    messages.success(request, "A new verification code was sent.")
    return redirect("my_otp")


@never_cache
@require_http_methods(["GET", "POST"])
def log_in(request):
    if request.user.is_authenticated:
        return redirect("index")
    if request.method == "POST":
        username = request.POST.get("username", "")
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None and is_email_verified_user(user):
            auth_login(request, user)
            return redirect("index")
        if is_locked(request, username):
            messages.error(request, LOCKED_MESSAGE)
        else:
            messages.error(request, "The username or password is incorrect.")
        return redirect("login")
    return render(request, "log.html")
