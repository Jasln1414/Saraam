from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import call, Mock, patch

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import AnonymousUser, User
from django.core import mail
from django.db import close_old_connections, connections
from django.http import Http404, HttpResponse
from django.template import RequestContext, Template
from django.test import (
    Client,
    RequestFactory,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
    skipUnlessDBFeature,
)
from django.urls import reverse
from django.utils import timezone
from allauth.socialaccount.models import SocialApp
from allauth.socialaccount.providers.google.provider import GoogleProvider
from allauth.account.models import EmailAddress
from allauth.core import context
from allauth.socialaccount.helpers import complete_social_login
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware

from admin_app.models import Brand, Category, Product, ProductColorImage, ProductSize
from accounts.adapters import (
    RegistrationAccountAdapter,
    RegistrationSocialAccountAdapter,
)
from accounts.models import (
    Address,
    PasswordResetChallenge,
    PendingRegistration,
    User_profile,
)
from accounts.registration import (
    _registration_otp_digest,
    _verify_pending_registration,
)
from accounts.views import change_password, delete_address, edit_address, edit_profile, invoice
from cart_app.models import Customer, OrderItem


class CustomerOwnershipTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(is_authenticated=True, pk=7, id=7)

    def make_request(self, method, path, *, user=None, data=None):
        request = getattr(self.factory, method.lower())(path, data=data or {})
        request.user = user or self.user
        return request

    def test_anonymous_user_cannot_edit_profile(self):
        request = self.make_request(
            "get",
            "/edit_profile/12/",
            user=SimpleNamespace(is_authenticated=False),
        )
        with patch("accounts.views.Customer.objects.get") as get_customer:
            response = edit_profile(request, 12)

        self.assertEqual(response.status_code, 302)
        get_customer.assert_not_called()

    def test_customer_cannot_edit_another_profile(self):
        request = self.make_request("post", "/edit_profile/12/")
        with (
            patch(
                "accounts.views.Customer.objects.get",
                side_effect=Customer.DoesNotExist,
            ) as get_customer,
            patch("accounts.views.messages.error"),
            patch("accounts.views.redirect", return_value=HttpResponse(status=302)),
        ):
            response = edit_profile(request, 12)

        self.assertEqual(response.status_code, 302)
        get_customer.assert_called_once_with(id=12, user=self.user)

    def test_customer_cannot_change_another_users_password(self):
        request = self.make_request("post", "/change_password/12/")
        with patch("accounts.views.User.objects.get") as get_user:
            with self.assertRaises(Http404):
                change_password(request, 12)

        get_user.assert_not_called()

    def test_customer_cannot_edit_another_users_address(self):
        request = self.make_request("post", "/edit_address/12/")
        with (
            patch(
                "accounts.views.Address.objects.get",
                side_effect=Address.DoesNotExist,
            ) as get_address,
            patch("accounts.views.messages.error"),
            patch("accounts.views.redirect", return_value=HttpResponse(status=302)),
        ):
            response = edit_address(request, 12)

        self.assertEqual(response.status_code, 302)
        get_address.assert_called_once_with(id=12, user=self.user)

    def test_address_delete_is_post_only(self):
        request = self.make_request("get", "/delete_address/12/")
        with patch("accounts.views.Address.objects.get") as get_address:
            response = delete_address(request, 12)

        self.assertEqual(response.status_code, 405)
        get_address.assert_not_called()

    def test_owner_can_delete_address(self):
        request = self.make_request("post", "/delete_address/12/")
        address = Mock(is_deleted=False)
        with (
            patch("accounts.views.Address.objects.get", return_value=address) as get_address,
            patch("accounts.views.messages.success"),
            patch("accounts.views.redirect", return_value=HttpResponse(status=302)),
        ):
            response = delete_address(request, 12)

        self.assertEqual(response.status_code, 302)
        get_address.assert_called_once_with(
            id=12,
            user=self.user,
            is_deleted=False,
        )
        self.assertTrue(address.is_deleted)
        address.save.assert_called_once_with()

    def test_invoice_lookup_is_scoped_to_customer(self):
        request = self.make_request("get", "/invoice/25/")
        customer = Mock()
        with patch(
            "accounts.views.get_object_or_404",
            side_effect=[customer, Http404],
        ) as get_object:
            with self.assertRaises(Http404):
                invoice(request, 25)

        self.assertEqual(
            get_object.call_args_list,
            [
                call(Customer, user=self.user),
                call(OrderItem, id=25, order__customer=customer),
            ],
        )


@override_settings(
    REGISTRATION_OTP_EXPIRY_SECONDS=300,
    REGISTRATION_OTP_MAX_ATTEMPTS=5,
    REGISTRATION_OTP_RESEND_COOLDOWN_SECONDS=60,
    REGISTRATION_OTP_MAX_SENDS=4,
    PENDING_REGISTRATION_EXPIRY_SECONDS=86400,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_HOST="smtp.test.invalid",
    EMAIL_HOST_USER="no-reply@example.invalid",
)
class RegistrationOtpTests(TestCase):
    registration_data = {
        "f_name": "Asha",
        "l_name": "Patel",
        "username": "newcustomer",
        "email": "newcustomer@example.invalid",
        "pass1": "SaramStrong#987",
        "pass2": "SaramStrong#987",
        "referral_code": "",
    }

    def register(self, data=None, *, send_result=1):
        registration_data = {**self.registration_data, **(data or {})}
        with (
            patch("accounts.registration.send_mail", return_value=send_result),
            patch("accounts.registration.secrets.randbelow", return_value=123456),
        ):
            return self.client.post(reverse("register"), registration_data)

    def begin_registration(self, data=None):
        response = self.register(data)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json().get("success"))
        self.assertNotIn("123456", response.content.decode())
        return PendingRegistration.objects.get()

    def test_registration_creates_only_pending_user_and_hashes_otp(self):
        pending = self.begin_registration()

        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(pending.normalized_email, "newcustomer@example.invalid")
        self.assertNotEqual(pending.otp_digest, "123456")
        self.assertEqual(pending.otp_attempts, 0)
        self.assertEqual(pending.otp_send_count, 1)
        otp_page = self.client.get(reverse("my_otp"))
        self.assertNotIn("123456", otp_page.content.decode())

    def test_successful_verification_activates_and_logs_in_account(self):
        self.begin_registration()

        response = self.client.post(reverse("my_otp"), {"otp": "123456"})

        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username="newcustomer")
        self.assertTrue(user.is_active)
        self.assertTrue(user.user_profile.is_verified)
        self.assertTrue(
            EmailAddress.objects.filter(
                user=user,
                email="newcustomer@example.invalid",
                verified=True,
                primary=True,
            ).exists()
        )
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))
        pending = PendingRegistration.objects.get(user=user)
        self.assertEqual(pending.status, PendingRegistration.Status.COMPLETED)
        self.assertEqual(pending.password_hash, "")
        self.assertEqual(pending.otp_digest, "")

    def test_incorrect_otp_is_rejected_and_counted(self):
        self.begin_registration()

        response = self.client.post(reverse("my_otp"), {"otp": "654321"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(PendingRegistration.objects.get().otp_attempts, 1)
        self.assertFalse(User.objects.filter(username="newcustomer").exists())

    def test_expired_otp_is_rejected(self):
        pending = self.begin_registration()
        pending.otp_expires_at = timezone.now() - timedelta(seconds=1)
        pending.save(update_fields=["otp_expires_at"])

        response = self.client.post(reverse("my_otp"), {"otp": "123456"})

        self.assertEqual(response.status_code, 302)
        pending.refresh_from_db()
        self.assertEqual(pending.status, PendingRegistration.Status.EXPIRED)
        self.assertFalse(User.objects.filter(username="newcustomer").exists())

    def test_used_otp_cannot_complete_registration_again(self):
        self.begin_registration()
        self.client.post(reverse("my_otp"), {"otp": "123456"})
        self.client.logout()

        response = self.client.post(reverse("my_otp"), {"otp": "123456"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.filter(username="newcustomer").count(), 1)
        self.assertEqual(
            PendingRegistration.objects.get().status,
            PendingRegistration.Status.COMPLETED,
        )

    def test_missing_otp_is_rejected_without_using_an_attempt(self):
        self.begin_registration()

        response = self.client.post(reverse("my_otp"), {})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(PendingRegistration.objects.get().otp_attempts, 0)
        self.assertFalse(User.objects.filter(username="newcustomer").exists())

    def test_excessive_attempts_lock_registration(self):
        self.begin_registration()
        for _ in range(5):
            self.client.post(reverse("my_otp"), {"otp": "000000"})

        pending = PendingRegistration.objects.get()
        self.assertEqual(pending.status, PendingRegistration.Status.LOCKED)
        self.client.post(reverse("my_otp"), {"otp": "123456"})
        self.assertFalse(User.objects.filter(username="newcustomer").exists())

    def test_resend_cooldown_prevents_another_email(self):
        self.begin_registration()
        with patch("accounts.registration.send_mail") as send_mail:
            response = self.client.post(reverse("resend_otp"))

        self.assertEqual(response.status_code, 302)
        send_mail.assert_not_called()
        self.assertEqual(PendingRegistration.objects.get().otp_send_count, 1)

    def test_resend_send_limit_is_enforced(self):
        pending = self.begin_registration()
        pending.otp_send_count = 4
        pending.otp_last_sent_at = timezone.now() - timedelta(seconds=61)
        pending.save(update_fields=["otp_send_count", "otp_last_sent_at"])
        with patch("accounts.registration.send_mail") as send_mail:
            response = self.client.post(reverse("resend_otp"))

        self.assertEqual(response.status_code, 302)
        send_mail.assert_not_called()
        pending.refresh_from_db()
        self.assertEqual(pending.otp_send_count, 4)

    def test_successful_resend_invalidates_the_previous_code(self):
        pending = self.begin_registration()
        pending.otp_last_sent_at = timezone.now() - timedelta(seconds=61)
        pending.save(update_fields=["otp_last_sent_at"])
        with (
            patch("accounts.registration.send_mail", return_value=1),
            patch("accounts.registration.secrets.randbelow", return_value=654321),
        ):
            response = self.client.post(reverse("resend_otp"))

        self.assertEqual(response.status_code, 302)
        pending.refresh_from_db()
        self.assertEqual(pending.otp_send_count, 2)
        self.client.post(reverse("my_otp"), {"otp": "123456"})
        self.assertFalse(User.objects.filter(username="newcustomer").exists())
        self.assertEqual(PendingRegistration.objects.get().otp_attempts, 1)

        self.client.post(reverse("my_otp"), {"otp": "654321"})
        self.assertTrue(User.objects.filter(username="newcustomer").exists())

    def test_email_failure_is_reported_without_claiming_delivery(self):
        with (
            patch(
                "accounts.registration.send_mail",
                side_effect=OSError("private SMTP details"),
            ),
            patch("accounts.registration.secrets.randbelow", return_value=123456),
        ):
            response = self.client.post(reverse("register"), self.registration_data)

        self.assertFalse(response.json()["success"])
        self.assertTrue(response.json()["pending"])
        self.assertIn("could not send", response.json()["message"].lower())
        self.assertNotIn("private SMTP details", response.content.decode())
        pending = PendingRegistration.objects.get()
        self.assertEqual(pending.status, PendingRegistration.Status.EMAIL_FAILED)
        self.assertEqual(pending.otp_digest, "")
        self.assertFalse(User.objects.filter(username="newcustomer").exists())

    def test_registration_does_not_print_the_otp(self):
        with patch("builtins.print") as print_mock:
            response = self.register()

        self.assertTrue(response.json()["success"])
        print_mock.assert_not_called()

    def test_duplicate_registration_does_not_replace_pending_credentials(self):
        pending = self.begin_registration()
        original_hash = pending.password_hash

        response = self.register(
            {
                "username": "attackername",
                "pass1": "DifferentStrong#123",
                "pass2": "DifferentStrong#123",
            }
        )

        self.assertFalse(response.json()["success"])
        pending.refresh_from_db()
        self.assertEqual(pending.username, "newcustomer")
        self.assertEqual(pending.password_hash, original_hash)
        self.assertEqual(PendingRegistration.objects.count(), 1)

    def test_referral_credit_is_applied_only_after_verification(self):
        referrer = User.objects.create_user(
            username="referrer",
            password="AnotherStrong#987",
        )
        customer = Customer.objects.get(user=referrer)
        wallet = referrer.wallet

        self.begin_registration({"referral_code": customer.referral_code})
        wallet.refresh_from_db()
        customer.refresh_from_db()
        self.assertEqual(wallet.balance, 0)
        self.assertEqual(customer.referral_count, 0)

        self.client.post(reverse("my_otp"), {"otp": "123456"})

        wallet.refresh_from_db()
        customer.refresh_from_db()
        self.assertEqual(wallet.balance, 100)
        self.assertEqual(customer.referral_count, 1)

    def test_unverified_account_cannot_log_in(self):
        user = User.objects.create_user(
            username="unverified",
            password="AnotherStrong#987",
            is_active=True,
        )
        User_profile.objects.create(user=user, is_verified=False)

        response = self.client.post(
            reverse("login"),
            {"username": "unverified", "password": "AnotherStrong#987"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_verified_account_can_log_in(self):
        user = User.objects.create_user(
            username="verified",
            password="AnotherStrong#987",
            is_active=True,
        )
        User_profile.objects.create(user=user, is_verified=True)

        response = self.client.post(
            reverse("login"),
            {"username": "verified", "password": "AnotherStrong#987"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_unverified_session_cannot_access_customer_pages(self):
        user = User.objects.create_user(
            username="blocked",
            password="AnotherStrong#987",
            is_active=True,
        )
        User_profile.objects.create(user=user, is_verified=False)
        self.client.force_login(user)

        response = self.client.get(reverse("profile"))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_allauth_cannot_bypass_custom_registration(self):
        request = RequestFactory().get("/accounts/signup/")

        self.assertFalse(RegistrationAccountAdapter().is_open_for_signup(request))
        self.assertFalse(
            RegistrationSocialAccountAdapter().is_open_for_signup(
                request,
                SimpleNamespace(),
            )
        )

    def test_registration_posts_require_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)

        self.assertEqual(
            csrf_client.post(reverse("register"), self.registration_data).status_code,
            403,
        )
        self.assertEqual(
            csrf_client.post(reverse("validate_register"), {}).status_code,
            403,
        )
        self.assertEqual(
            csrf_client.post(reverse("my_otp"), {"otp": "123456"}).status_code,
            403,
        )
        self.assertEqual(
            csrf_client.post(reverse("resend_otp")).status_code,
            403,
        )
        self.assertEqual(
            csrf_client.post(reverse("login"), {}).status_code,
            403,
        )


@skipUnlessDBFeature("has_select_for_update")
class RegistrationConcurrencyTests(TransactionTestCase):
    def test_simultaneous_correct_codes_create_only_one_user(self):
        pending = PendingRegistration.objects.create(
            username="concurrent",
            normalized_email="concurrent@example.invalid",
            first_name="Asha",
            last_name="Patel",
            password_hash=make_password("SaramStrong#987"),
            otp_digest="",
            otp_expires_at=timezone.now() + timedelta(minutes=5),
            otp_send_count=1,
            registration_expires_at=timezone.now() + timedelta(days=1),
        )
        pending.otp_digest = _registration_otp_digest(
            pending.pk,
            pending.otp_send_count,
            "123456",
        )
        pending.save(update_fields=["otp_digest"])
        barrier = Barrier(2)

        def verify():
            close_old_connections()
            barrier.wait()
            result = _verify_pending_registration(pending.pk, "123456")
            connections.close_all()
            return result

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: verify(), range(2)))

        self.assertEqual(sum(user is not None for user, _ in results), 1)
        self.assertEqual(User.objects.filter(username="concurrent").count(), 1)


@override_settings(
    PASSWORD_RESET_OTP_EXPIRY_SECONDS=300,
    PASSWORD_RESET_MAX_ATTEMPTS=5,
    PASSWORD_RESET_RESEND_COOLDOWN_SECONDS=60,
    PASSWORD_RESET_MAX_SENDS=4,
    PASSWORD_RESET_CHALLENGE_EXPIRY_SECONDS=900,
)
class PasswordResetChallengeSecurityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="resetcustomer",
            email="resetcustomer@example.invalid",
            password="OldPassword#123",
        )

    def make_challenge(self, **overrides):
        values = {
            "normalized_email": self.user.email,
            "user": self.user,
            "challenge_expires_at": timezone.now() + timedelta(minutes=15),
            "status": PasswordResetChallenge.Status.VERIFIED,
            "verified_at": timezone.now(),
        }
        values.update(overrides)
        return PasswordResetChallenge.objects.create(**values)

    def test_reset_without_verified_challenge_is_rejected(self):
        response = self.client.post(
            reverse("reset_pass"),
            {
                "newpassword": "NewPassword#123",
                "confirmpassword": "NewPassword#123",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OldPassword#123"))

    def test_expired_locked_and_completed_challenges_cannot_reset(self):
        states = (
            {
                "challenge_expires_at": timezone.now() - timedelta(seconds=1),
                "status": PasswordResetChallenge.Status.VERIFIED,
            },
            {"status": PasswordResetChallenge.Status.LOCKED},
            {"status": PasswordResetChallenge.Status.COMPLETED},
        )
        for state in states:
            challenge = self.make_challenge(**state)
            session = self.client.session
            session["password_reset_challenge_id"] = challenge.pk
            session["verifyotp"] = challenge.pk
            session.save()
            response = self.client.post(
                reverse("reset_pass"),
                {
                    "newpassword": "NewPassword#123",
                    "confirmpassword": "NewPassword#123",
                },
            )
            self.assertEqual(response.status_code, 302)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OldPassword#123"))

    def test_verified_challenge_can_reset_password_and_is_completed(self):
        challenge = self.make_challenge()
        session = self.client.session
        session["password_reset_challenge_id"] = challenge.pk
        session["verifyotp"] = challenge.pk
        session.save()

        response = self.client.post(
            reverse("reset_pass"),
            {
                "newpassword": "NewPassword#123",
                "confirmpassword": "NewPassword#123",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        challenge.refresh_from_db()
        self.assertTrue(self.user.check_password("NewPassword#123"))
        self.assertEqual(
            challenge.status,
            PasswordResetChallenge.Status.COMPLETED,
        )
        self.assertIsNotNone(challenge.completed_at)

        reuse = self.client.post(
            reverse("reset_pass"),
            {
                "newpassword": "AnotherPassword#123",
                "confirmpassword": "AnotherPassword#123",
            },
        )
        self.assertEqual(reuse.status_code, 302)

    def test_locked_and_completed_challenges_cannot_be_resend_replaced(self):
        for status in (
            PasswordResetChallenge.Status.LOCKED,
            PasswordResetChallenge.Status.COMPLETED,
        ):
            challenge = self.make_challenge(status=status)
            session = self.client.session
            session["password_reset_challenge_id"] = challenge.pk
            session["verifyotp"] = challenge.pk
            session.save()

            response = self.client.post(
                reverse("verify_email"),
                {"email": self.user.email, "action": "resend"},
            )

            self.assertEqual(response.status_code, 302)
            challenge.refresh_from_db()
            self.assertEqual(challenge.status, status)

    def test_successful_otp_verification_cannot_be_reused(self):
        challenge = self.make_challenge(status=PasswordResetChallenge.Status.PENDING)
        session = self.client.session
        session["password_reset_challenge_id"] = challenge.pk
        session["verifyotp"] = challenge.pk
        session.save()
        challenge.otp_digest = ""
        challenge.otp_attempts = 0
        challenge.otp_expires_at = timezone.now() + timedelta(minutes=5)
        otp = "123456"
        challenge.otp_send_count = 1
        challenge.save(
            update_fields=[
                "otp_digest",
                "otp_attempts",
                "otp_expires_at",
                "otp_send_count",
            ]
        )
        challenge.otp_digest = __import__(
            "accounts.views",
            fromlist=["_password_reset_digest"],
        )._password_reset_digest(challenge, otp)
        challenge.save(update_fields=["otp_digest"])

        first = self.client.post(
            reverse("verify_otp"),
            self.otp_data("123456"),
        )
        second = self.client.post(
            reverse("verify_otp"),
            self.otp_data("123456"),
        )

        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, PasswordResetChallenge.Status.VERIFIED)

    def otp_data(self, code):
        return {f"otp{i}": digit for i, digit in enumerate(code, 1)}

    def start_reset(self, client=None, email=None):
        return (client or self.client).post(
            reverse("verify_email"), {"email": email or self.user.email}
        )

    def sent_code(self):
        return mail.outbox[-1].body.rsplit(" ", 1)[1]

    def wrong_code(self):
        return "000000" if self.sent_code() != "000000" else "111111"

    def allow_resend(self):
        PasswordResetChallenge.objects.update(
            otp_last_sent_at=timezone.now() - timedelta(minutes=2)
        )

    def test_full_reset_flow(self):
        self.assertRedirects(self.start_reset(), reverse("verify_otp"))
        self.assertRegex(self.sent_code(), r"^[0-9]{6}$")
        self.assertRedirects(
            self.client.post(reverse("verify_otp"), self.otp_data(self.sent_code())),
            reverse("reset_pass"),
        )
        self.client.post(
            reverse("reset_pass"),
            {"newpassword": "NewPassword#123", "confirmpassword": "NewPassword#123"},
        )
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewPassword#123"))

    @override_settings(PASSWORD_RESET_MAX_ATTEMPTS=3)
    def test_resend_and_restart_do_not_give_extra_guesses(self):
        self.start_reset()
        for _ in range(2):
            self.client.post(reverse("verify_otp"), self.otp_data(self.wrong_code()))
        self.allow_resend()
        self.client.post(reverse("verify_email"), {"action": "resend"})
        self.assertEqual(len(mail.outbox), 2)
        self.client.post(reverse("verify_otp"), self.otp_data(self.wrong_code()))
        challenge = PasswordResetChallenge.objects.get()
        self.assertEqual(challenge.status, PasswordResetChallenge.Status.LOCKED)

        self.allow_resend()
        other = Client()
        self.assertRedirects(self.start_reset(other), reverse("verify_email"))
        self.assertEqual(PasswordResetChallenge.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 2)

        PasswordResetChallenge.objects.update(
            challenge_expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertRedirects(self.start_reset(other), reverse("verify_otp"))

    def test_only_the_browser_that_entered_the_code_can_reset(self):
        other = Client()
        self.start_reset(other)
        self.start_reset()
        self.client.post(reverse("verify_otp"), self.otp_data(self.sent_code()))
        response = other.post(
            reverse("reset_pass"),
            {"newpassword": "NewPassword#123", "confirmpassword": "NewPassword#123"},
        )
        self.assertRedirects(response, reverse("verify_email"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OldPassword#123"))

    def test_failed_email_can_be_retried_straight_away(self):
        with patch("accounts.views.send_mail", side_effect=OSError):
            self.assertRedirects(self.start_reset(), reverse("verify_email"))
        self.assertRedirects(self.start_reset(), reverse("verify_otp"))
        self.assertEqual(len(mail.outbox), 1)

    def test_unknown_email_gets_the_same_page_without_an_email(self):
        response = self.start_reset(email="nobody@example.invalid")
        self.assertRedirects(response, reverse("verify_otp"))
        self.assertEqual(len(mail.outbox), 0)


class PagingTests(SimpleTestCase):
    def render(self, request, items, per_page=2):
        request.user = AnonymousUser()
        template = Template(
            "{% load paging %}{% paginate items n as page %}"
            "{% for i in page %}[{{ i }}]{% endfor %}{% page_links page %}"
        )
        return template.render(RequestContext(request, {"items": items, "n": per_page}))

    def test_shows_one_page_and_keeps_the_filters(self):
        html = self.render(RequestFactory().get("/", {"page": "2", "brand": "7"}), [1, 2, 3, 4, 5])
        self.assertIn("[3][4]", html)
        self.assertNotIn("[5]", html)
        self.assertIn('href="?brand=7&amp;page=3"', html)
        self.assertIn("Showing 3–4 of 5", html)

    def test_bad_page_numbers_do_not_crash(self):
        self.assertIn("[1][2]", self.render(RequestFactory().get("/", {"page": "abc"}), [1, 2, 3]))
        self.assertIn("[3]", self.render(RequestFactory().get("/", {"page": "99"}), [1, 2, 3]))

    def test_short_or_missing_lists_have_no_buttons(self):
        self.assertNotIn("page-links", self.render(RequestFactory().get("/"), [1, 2]))
        self.assertNotIn("page-links", self.render(RequestFactory().get("/"), None))

    def test_search_form_results_are_all_shown(self):
        self.assertIn("[1][2][3]", self.render(RequestFactory().post("/"), [1, 2, 3]))


class ShopFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        category = Category.objects.create(name="Women")
        cls.brand = Brand.objects.create(name="Acme")
        cls.items = {}
        for name, color, size, quantity in (
            ("Dress", "BLUE", "M", 5), ("Shirt", "Blue", "L", 5), ("Jeans", "Red", "M", 0),
        ):
            product = Product.objects.create(name=name, category=category, brand=cls.brand, price=100, sku=name)
            item = ProductColorImage.objects.create(product=product, color=color, image1="x.jpg", image2="x.jpg", image3="x.jpg", image4="x.jpg")
            ProductSize.objects.create(productcolor=item, size=size, quantity=quantity)

    def names(self, **query):
        response = self.client.get(reverse("shop_page"), query)
        self.assertEqual(response.status_code, 200)
        return [item.product.name for item in response.context["products_color"]]

    def test_dropdowns_left_on_all_show_everything(self):
        self.assertEqual(self.names(category="", brand="", size="", color="", ordering=""), ["Dress", "Jeans", "Shirt"])

    def test_size_only_finds_items_in_stock(self):
        self.assertEqual(self.names(size="M"), ["Dress"])

    def test_colour_ignores_capital_letters(self):
        self.assertEqual(self.names(color="blue"), ["Dress", "Shirt"])

    def test_filters_work_together(self):
        self.assertEqual(self.names(brand=self.brand.id, color="Blue", size="L"), ["Shirt"])

    def test_home_page_shows_clothes_before_accessories(self):
        for number, name in enumerate(("Men", "Baby", "Accessories", "Watches")):
            category = Category.objects.create(name=name)
            product = Product.objects.create(name=f"{name} item", category=category, price=100, sku=f"HOME-{number}")
            ProductColorImage.objects.create(product=product, color="Red", image1="x.jpg", image2="x.jpg", image3="x.jpg", image4="x.jpg")
        shown = [item.product.name for item in self.client.get(reverse("index")).context["products_color"]]
        self.assertEqual(shown, ["Jeans", "Men item", "Baby item", "Shirt", "Dress", "Watches item", "Accessories item"])

    def test_old_filter_address_goes_to_the_shop(self):
        response = self.client.get(reverse("filtered_products_cat"), {"brand": self.brand.id})
        self.assertRedirects(response, f"{reverse('shop_page')}?brand={self.brand.id}")

    def test_visitors_see_products_and_dropdowns_on_the_home_page(self):
        response = self.client.get(reverse("index"))
        self.assertContains(response, "Dress")
        self.assertContains(response, 'class="filter-bar"')


class GoogleSignInTests(TestCase):
    def google(self, email, verified=True):
        """Finish a Google sign-in the way the callback does, without contacting Google."""
        request = RequestFactory().get("/accounts/google/login/callback/")
        SessionMiddleware(lambda r: None).process_request(request)
        MessageMiddleware(lambda r: None).process_request(request)
        request.user = AnonymousUser()
        login = SocialLogin(
            user=User(email=email, first_name="Asha"),
            account=SocialAccount(provider="google", uid=f"uid-{email}", extra_data={"email": email}),
            email_addresses=[EmailAddress(email=email, verified=verified, primary=True)],
            provider=GoogleProvider(request, app=SocialApp(provider="google")),
        )
        with context.request_context(request):
            response = complete_social_login(request, login)
        return request, response

    def signed_in(self, request):
        return request.session.get("_auth_user_id")

    def test_new_customer_can_join_and_use_the_account_pages(self):
        request, response = self.google("new@example.invalid")
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email="new@example.invalid")
        self.assertEqual(self.signed_in(request), str(user.pk))
        self.assertTrue(Customer.objects.filter(user=user).exists())
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        for name in ("index", "profile", "view_all_order", "address"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_coming_back_opens_the_same_account(self):
        self.google("again@example.invalid")
        request, _ = self.google("again@example.invalid")
        self.assertEqual(User.objects.filter(email="again@example.invalid").count(), 1)
        self.assertTrue(self.signed_in(request))

    def test_verified_customer_keeps_account_and_password(self):
        user = User.objects.create_user("asha", "asha@example.invalid", "SaramStrong#987")
        EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        request, _ = self.google("asha@example.invalid")
        self.assertEqual(self.signed_in(request), str(user.pk))
        user.refresh_from_db()
        self.assertTrue(user.check_password("SaramStrong#987"))

    def test_refused_for_admin_unproven_and_unverified_emails(self):
        admin = User.objects.create_superuser("boss", "boss@example.invalid", "SaramStrong#987")
        EmailAddress.objects.create(user=admin, email=admin.email, verified=True, primary=True)
        User.objects.create_user("other", "other@example.invalid", "SaramStrong#987")
        before = User.objects.count()
        for email, verified in (("boss@example.invalid", True), ("other@example.invalid", True), ("x@example.invalid", False)):
            request, response = self.google(email, verified)
            self.assertIsNone(self.signed_in(request), email)
            self.assertEqual(response.url, reverse("login"), email)
        self.assertEqual(User.objects.count(), before)

    def test_pages_use_the_shop_design(self):
        self.assertContains(self.client.get("/accounts/google/login/"), "saram-ui.css")
        self.assertRedirects(self.client.get("/accounts/login/"), reverse("login"))
        self.assertRedirects(self.client.get("/accounts/signup/"), reverse("register"))
        for name in ("login", "register"):
            self.assertContains(self.client.get(reverse(name)), "Continue with Google")

    @override_settings(DEBUG=True)
    def test_localhost_moves_to_the_address_google_accepts(self):
        response = self.client.get("/login/?next=/", HTTP_HOST="localhost:8000")
        self.assertRedirects(response, "http://127.0.0.1:8000/login/?next=/", fetch_redirect_response=False)

    def test_failed_sign_in_returns_to_login_with_a_message(self):
        response = self.client.get("/accounts/google/login/callback/", {"error": "access_denied"}, follow=True)
        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, "Google sign")

    def test_google_always_asks_which_account_to_use(self):
        response = self.client.post("/accounts/google/login/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("prompt=select_account", response["Location"])


class ReturnDetailsTests(TestCase):
    def setUp(self):
        from admin_app.models import Brand, Category, Product, ProductColorImage, ProductSize
        from cart_app.models import Order, OrderItem, Shipping_address

        self.user = User.objects.create_user("asha", "asha@example.com", "pw-Asha-1")
        self.other = User.objects.create_user("ravi", "ravi@example.com", "pw-Ravi-1")
        self.admin = User.objects.create_superuser("boss", "boss@example.com", "pw-Boss-1")
        customer, _ = Customer.objects.get_or_create(user=self.user)
        Customer.objects.get_or_create(user=self.other)
        for user in (self.user, self.other):
            User_profile.objects.update_or_create(user=user, defaults={"is_verified": True})
        product = Product.objects.create(
            name="Red Dress", description="Soft cotton dress", price=500, sku="RED-1",
            category=Category.objects.create(name="Women"), brand=Brand.objects.create(name="B"),
        )
        picture = ProductColorImage.objects.create(
            product=product, color="Red", image1="a.jpg", image2="a.jpg", image3="a.jpg", image4="a.jpg"
        )
        self.size = ProductSize.objects.create(productcolor=picture, size="M", quantity=3)
        order = Order.objects.create(customer=customer, payment_method="COD", tracking_id="TRACK1", total=599, subtotal=500)
        Shipping_address.objects.create(
            order=order, first_name="Asha", last_name="K", house_name="Rose Villa",
            city="Kochi", state="Kerala", postal_code="682001", country="India", phone_number="9000000000",
        )
        self.item = OrderItem.objects.create(order=order, product=picture, status="Delivered", each_price=500, size="M", qty=1)

    def test_return_details_reach_customer_and_admin(self):
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.client.post(reverse("request_return_product", args=[self.item.pk]), {"reason": "Damaged", "details": "Sleeve is torn"})
        for page in (reverse("my_returns"), reverse("view_status", args=[self.item.pk]), reverse("view_order", args=[self.item.order_id])):
            self.assertContains(self.client.get(page), "Damaged: Sleeve is torn")
        self.assertContains(self.client.get(reverse("view_status", args=[self.item.pk])), "Rose Villa")
        self.assertEqual(self.client.get(reverse("returns")).status_code, 302)

        self.client.force_login(self.other, backend="django.contrib.auth.backends.ModelBackend")
        self.assertNotContains(self.client.get(reverse("my_returns")), "Sleeve is torn")

        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("returns"))
        for text in ("Damaged: Sleeve is torn", "Rose Villa", "Approve return"):
            self.assertContains(page, text)
        # No money before approval, and none before the item is back
        pay = reverse("return_order", args=[self.item.pk])
        self.client.post(pay, {"condition": "good"})
        self.assertIsNone(self.item.refund)
        self.client.post(reverse("approve_return", args=[self.item.pk]))
        self.assertIsNone(self.item.refund)
        self.client.post(pay)
        self.assertIsNone(self.item.refund)
        self.assertContains(self.client.get(reverse("returns"), {"show": "approved"}), "Received, pay refund")
        self.client.post(pay, {"condition": "good"})
        self.client.post(pay, {"condition": "good"})
        self.assertEqual(self.item.wallet_transaction_set.count(), 1)
        self.size.refresh_from_db()
        self.assertEqual(self.size.quantity, 4)
        page = self.client.get(reverse("admin_order", args=[self.item.order_id]))
        self.assertContains(page, self.item.refund.transaction_id)
        self.assertNotContains(page, "Received, pay refund")

        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertContains(self.client.get(reverse("my_returns")), self.item.refund.transaction_id)

    def test_admin_can_change_delivery_status(self):
        self.item.status = "Order Placed"
        self.item.save()
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.assertContains(self.client.get(reverse("admin_order", args=[self.item.order_id])), "Delivery status")
        response = self.client.post(
            reverse("update_status"), {"order_item_id": self.item.pk, "new_status": "Shipped"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(response.json()["status"], "success")
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, "Shipped")

    def test_dashboard_shows_sales_returns_and_what_is_left(self):
        from cart_app.models import Order

        back = Order.objects.create(customer=self.item.order.customer, payment_method="COD", tracking_id="TRACK2", total=299, subtotal=200)
        OrderItem.objects.create(order=back, product=self.item.product, status="Returned", return_product=True, each_price=200, size="M", qty=1)
        OrderItem.objects.create(order=back, product=self.item.product, status="Shipped", each_price=900, size="M", qty=1)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        this_month = timezone.localtime().strftime("%Y-%m")
        for query in ({}, {"month": this_month}, {"month": "wrong"}):
            page = self.client.get(reverse("dashboard"), query).context
            self.assertEqual((page["sold_total"], page["returned_total"], page["kept_total"]), (700, 200, 500))
            self.assertEqual(sum(point["sold"] for point in page["chart"]), 700)
        self.assertEqual({step["name"]: step["count"] for step in page["steps"]}, {
            "Order placed": 0, "Shipped": 1, "Out for delivery": 0, "Delivered": 1, "Returned": 1, "Cancelled": 0,
        })
        report = self.client.get(reverse("sales_report"))
        self.assertContains(report, "500")

    def test_add_to_cart_answers_the_pop_up(self):
        add = reverse("add_to_cart", args=[self.item.product.pk])
        background = {"X-Requested-With": "XMLHttpRequest"}
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.post(add, {"size": "M", "quantity": 9}, headers=background).status_code, 400)
        self.assertEqual(self.client.post(add, {"size": "XL", "quantity": 1}, headers=background).status_code, 400)
        answer = self.client.post(add, {"size": "M", "quantity": 2}, headers=background).json()
        self.assertEqual((answer["status"], answer["count"], answer["subtotal"]), ("success", 1, 1000))
        again = self.client.post(add, {"size": "M", "quantity": 1}, headers=background)
        self.assertEqual(again.json()["message"], "Product already in cart.")
        page = self.client.get(reverse("shop_cart"))
        self.assertContains(page, "₹1000.00")
        self.assertContains(page, "₹1099.00")

    def test_add_to_cart_still_works_without_javascript(self):
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        response = self.client.post(reverse("add_to_cart", args=[self.item.product.pk]), {"size": "M", "quantity": 1})
        self.assertRedirects(response, reverse("shop_cart"))

    def test_category_offer_has_a_calendar_and_only_the_dates_in_use(self):
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("add_category_offer"))
        self.assertContains(page, '<input type="date" name="end_date"', count=1)
        self.assertNotContains(page, "discount_start_date")
        category = self.item.product.product.category
        ends = timezone.now().date() + timedelta(days=5)
        data = {"category": category.pk, "offer_name": "", "discount_percentage": 20, "end_date": ends, "is_active": "on"}
        self.assertEqual(self.client.post(reverse("add_category_offer"), data).status_code, 200)
        self.assertRedirects(self.client.post(reverse("add_category_offer"), {**data, "offer_name": "New Year"}), reverse("category_offer"))
        self.assertContains(self.client.get(reverse("category_offer")), ends.strftime("%d %b %Y"))

    def test_admin_product_steps_lead_to_each_other(self):
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        product = self.item.product.product
        page = self.client.get(reverse("product_image"), {"product": product.pk})
        self.assertContains(page, f'<option value="{product.pk}" selected>')
        for name in ("product", "add_product", "product_image", "product_size"):
            self.assertContains(self.client.get(reverse(name)), "Photos and colour")
        page = self.client.get(reverse("product_size"), {"color": self.item.product.pk})
        self.assertContains(page, "M: 3")
        ProductColorImage.objects.filter(pk=self.item.product.pk).update(is_deleted=True)
        for name in ("product_image", "product_size"):
            self.assertNotContains(self.client.get(reverse(name)), "Red Dress")

    def test_admin_order_page_opens_without_a_delivery_address(self):
        from cart_app.models import Shipping_address
        Shipping_address.objects.all().delete()
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(reverse("admin_order", args=[self.item.order_id])).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin_order", args=[999999])).status_code, 404)

    def test_admin_can_add_and_edit_a_brand(self):
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        data = {"brand_name": "SARAAM Studio", "description": "Jackets and tops for women."}
        self.client.post(reverse("add_brand"), data)
        brand = Brand.objects.get(name="SARAAM Studio")
        self.assertContains(self.client.post(reverse("add_brand"), {**data, "brand_name": "saraam studio"}), "already exists")
        self.client.post(reverse("edit_brand", args=[brand.pk]), {**data, "brand_name": "SARAAM Women"})
        brand.refresh_from_db()
        self.assertEqual(brand.name, "SARAAM Women")
        self.client.post(reverse("delete_brand", args=[brand.pk]))
        self.assertNotContains(self.client.get(reverse("add_product")), "SARAAM Women")

    def test_admin_coupon_form_checks_the_values(self):
        from admin_app.models import Coupon
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        ends = (timezone.now() + timedelta(days=20)).date().isoformat()
        data = {"coupon_code": "FIRST10", "name": "First", "discount_percentage": 10, "usage_limit": 1,
                "minimum_amount": 500, "maximum_amount": 5000, "end_date": ends}
        self.client.post(reverse("add_coupon"), data)
        self.client.post(reverse("add_coupon"), {**data, "coupon_code": "SECOND10"})
        second = Coupon.objects.get(coupon_code="SECOND10")
        self.assertContains(self.client.post(reverse("edit_coupon", args=[second.pk]), data), "already exists")
        self.client.post(reverse("add_coupon"), {**data, "coupon_code": "WRONG", "minimum_amount": 9000})
        self.assertFalse(Coupon.objects.filter(coupon_code="WRONG").exists())
        self.assertContains(self.client.get(reverse("edit_coupon", args=[second.pk])), ends)

    def test_order_status_must_be_a_real_step(self):
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        answer = self.client.post(reverse("update_status"), {"order_item_id": self.item.pk, "new_status": "Nonsense"})
        self.assertEqual(answer.json()["status"], "error")

    def test_brand_shows_on_the_cards_and_in_search(self):
        for page in (reverse("index"), reverse("shop_page")):
            self.assertContains(self.client.get(page), '<p class="pcard-brand">B</p>')
        Brand.objects.update(name="SARAAM Studio")
        self.assertContains(self.client.get(reverse("shop_page"), {"search": "studio"}), "Red Dress")

    def test_cards_show_the_real_discount_and_the_wish_list_button(self):
        product, color = self.item.product.product, self.item.product
        product.percentage = 25
        product.save()
        heart = reverse("wishlist_add", args=[color.pk])
        for page in (reverse("index"), reverse("shop_page")):
            self.client.logout()
            guest = self.client.get(page)
            self.assertContains(guest, "25% OFF")
            self.assertNotContains(guest, heart)  # guests are sent to the login page
            self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
            self.assertContains(self.client.get(page), heart)
        self.assertEqual(product.offer_price, product.price * 75 / 100)
        self.client.post(heart)
        wish_list = self.client.get(reverse("wishlist_view"))
        self.assertContains(wish_list, product.name)
        self.assertContains(wish_list, reverse("add_to_cart", args=[color.pk]))

    def test_home_and_shop_have_the_search_bar(self):
        for page in (reverse("index"), reverse("shop_page")):
            self.assertContains(self.client.get(page), 'id="search-form"', count=1)
        self.assertContains(self.client.get(reverse("shop_page"), {"search": "red"}), 'name="search" value="red"')

    def test_unknown_colours_get_a_rainbow_dot(self):
        from accounts.templatetags.color_filters import color_hex

        self.assertEqual(color_hex(" Navy "), "#1c2f5c")
        self.assertIn("conic-gradient", color_hex("Multicolour"))

    def test_admin_can_add_watch_and_chain_sizes(self):
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        for size in ("42 mm", "18 inch", "6-12M", "<b>", "much too long size"):
            self.client.post(reverse("product_size"), {"product_color": self.item.product.pk, "size": size, "quantity": 4})
        self.assertEqual(set(self.item.product.size.values_list("size", flat=True)), {"M", "42 mm", "18 inch", "6-12M"})

    def test_refused_return_shows_the_reason_and_pays_nothing(self):
        backend = "django.contrib.auth.backends.ModelBackend"
        ask = reverse("request_return_product", args=[self.item.pk])
        self.client.force_login(self.user, backend=backend)
        self.client.post(ask, {"reason": "Other"})
        self.item.refresh_from_db()
        self.assertFalse(self.item.request_return)
        self.client.post(ask, {"reason": "Wrong size"})
        self.client.post(reverse("reject_return", args=[self.item.pk]), {"reason": "Return time is over"})
        self.item.refresh_from_db()
        self.assertEqual(self.item.return_state, "waiting")

        self.client.force_login(self.admin, backend=backend)
        self.client.post(reverse("reject_return", args=[self.item.pk]), {"reason": "Other", "details": "Stain on sleeve"})
        self.client.post(reverse("return_order", args=[self.item.pk]))
        self.item.refresh_from_db()
        self.assertEqual(self.item.return_state, "rejected")
        self.assertIsNone(self.item.refund)
        self.assertContains(self.client.get(reverse("returns"), {"show": "rejected"}), "Stain on sleeve")
        self.assertNotContains(self.client.get(reverse("returns"), {"show": "waiting"}), "Red Dress")

        self.client.force_login(self.user, backend=backend)
        for page in (reverse("my_returns"), reverse("view_status", args=[self.item.pk])):
            self.assertContains(self.client.get(page), "Stain on sleeve")
        self.client.post(ask, {"reason": "Damaged"})
        self.item.refresh_from_db()
        self.assertFalse(self.item.request_return)

    def test_refunds_use_the_price_paid_even_after_a_price_change(self):
        from cart_app.models import Wallet

        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        order = self.item.order
        order.payment_method, order.paid, order.discounted_price = "Stripe INR", True, 50
        order.save()
        Product.objects.filter(pk=self.item.product.product_id).update(price=900)
        self.item.request_return = True
        self.item.save()
        self.client.post(reverse("approve_return", args=[self.item.pk]))
        self.client.post(reverse("return_order", args=[self.item.pk]), {"condition": "damaged"})
        self.assertEqual(self.item.refund.money_deposit, 450)
        self.size.refresh_from_db()
        self.assertEqual(self.size.quantity, 3)  # Damaged items do not go back on sale

        order.discounted_price = 0
        order.save()
        cancelled = OrderItem.objects.create(
            order=order, product=self.item.product, status="Order Placed", each_price=500, size="M", qty=1, request_cancel=True
        )
        self.client.post(reverse("cancel_order", args=[cancelled.pk]))
        self.assertEqual(cancelled.refund.money_deposit, 500)
        self.assertEqual(Wallet.objects.get(user=self.user).balance, 950)

    def test_return_time_starts_at_delivery(self):
        now = timezone.now()
        OrderItem.objects.filter(pk=self.item.pk).update(created_at=now - timedelta(days=20), delivered_at=now - timedelta(days=2))
        self.item.refresh_from_db()
        self.assertTrue(self.item.can_return)
        OrderItem.objects.filter(pk=self.item.pk).update(delivered_at=now - timedelta(days=8))
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.client.post(reverse("request_return_product", args=[self.item.pk]), {"reason": "Damaged"})
        self.item.refresh_from_db()
        self.assertFalse(self.item.can_return)
        self.assertFalse(self.item.request_return)

    def test_delivery_date_is_saved_and_customers_cannot_approve(self):
        backend = "django.contrib.auth.backends.ModelBackend"
        OrderItem.objects.filter(pk=self.item.pk).update(status="Shipped")
        self.client.force_login(self.admin, backend=backend)
        self.client.post(reverse("update_status"), {"order_item_id": self.item.pk, "new_status": "Delivered"})
        self.item.refresh_from_db()
        self.assertIsNotNone(self.item.delivered_at)
        OrderItem.objects.filter(pk=self.item.pk).update(request_return=True)
        self.client.force_login(self.user, backend=backend)
        self.client.post(reverse("approve_return", args=[self.item.pk]))
        self.item.refresh_from_db()
        self.assertEqual(self.item.return_state, "waiting")

    def test_sales_report_shows_the_money_customers_paid(self):
        import zipfile
        from datetime import datetime, timezone as tz
        from io import BytesIO

        from admin_app.views import _sales_report_data
        from cart_app.models import Order, OrderItem

        # Two different items in one order: 3 pieces, coupon of 90, so 30 off each piece
        order = Order.objects.create(
            customer=self.item.order.customer, payment_method="COD", tracking_id="TRACK2", total=909, discounted_price=90
        )
        for price, qty in ((200, 2), (500, 1)):
            item = OrderItem.objects.create(
                order=order, product=self.item.product, status="Delivered", each_price=price, size="M", qty=qty
            )
            OrderItem.objects.filter(pk=item.pk).update(created_at=datetime(2025, 3, 31, 18, 0, tzinfo=tz.utc))
        product = self.item.product.product
        product.price = 9999  # today's price must not change old sales
        product.save()

        march = {"count": 2, "total": 810, "total_discount": 90}
        self.assertEqual(sorted(sale.paid for sale in _sales_report_data({})[0]), [340, 470, 500])
        for dates in ({"month": "2025-03"}, {"year": "2025"}, {"from_date": "2025-03-01", "to_date": "2025-03-31"}):
            self.assertEqual(_sales_report_data(dates)[1], march)

        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("sales_report"), {"from": "2025-03-01", "to": "2025-03-31", "month": "", "year": ""})
        self.assertContains(page, "₹810")
        self.assertContains(page, 'name="from"', count=1)
        self.assertNotContains(page, "₹9999")
        excel = self.client.get(reverse("download_sales_report"), {"format": "excel"})
        sheet = zipfile.ZipFile(BytesIO(excel.content)).read("xl/worksheets/sheet1.xml").decode()
        for number in (340, 470, 810):
            self.assertIn(f"<v>{number}</v>", sheet)
        self.assertNotIn("<v>9999</v>", sheet)
        self.assertTrue(self.client.get(reverse("download_sales_report"), {"format": "pdf"}).content.startswith(b"%PDF"))
        self.assertRedirects(self.client.get(reverse("sales_report"), {"year": "abc"}), reverse("sales_report"))
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        self.assertRedirects(
            self.client.get(reverse("download_sales_report"), {"format": "pdf"}), reverse("admin_login"), fetch_redirect_response=False
        )

    def test_each_shop_section_has_its_own_colour(self):
        for section, tone in (("men", "toned men-side"), ("baby", "toned baby-side"), ("accessories", "toned accessories-side")):
            self.assertContains(self.client.get(reverse("shop_page"), {"section": section}), f'<body class="saram-ui {tone}">')
        for section in ("women", "", "<script>"):
            self.assertContains(self.client.get(reverse("shop_page"), {"section": section}), '<body class="saram-ui">')
        # This product is in Women, so its page keeps the rose colour
        self.assertContains(self.client.get(reverse("product_detail", args=[self.item.product.pk])), '<body class="saram-ui">')


class BeforeHostingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("asha", "asha@example.com", "pw-Asha-1")
        self.customer, _ = Customer.objects.get_or_create(user=self.user)
        User_profile.objects.update_or_create(user=self.user, defaults={"is_verified": True})
        self.client.force_login(self.user)

    def change_password(self, new):
        self.client.post(
            reverse("change_password", args=[self.user.pk]),
            {"current_password": "pw-Asha-1", "new_password": new, "confirm_password": new},
        )
        self.user.refresh_from_db()
        return self.user.check_password(new)

    def test_easy_password_is_refused_and_a_good_one_keeps_the_customer_logged_in(self):
        self.assertFalse(self.change_password("12345678"))
        self.assertTrue(self.change_password("Lily-Rose#88"))
        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)

    def test_letters_are_refused_as_a_phone_number(self):
        data = {
            "first_name": "Asha", "last_name": "K", "email": "asha@example.com", "house_name": "Rose Villa",
            "city": "Kochi", "state": "Kerala", "country": "India", "postal_code": "682001",
            "mobile_number": "abcdefghij",
        }
        for name in ("add_address", "add_address_"):
            self.client.post(reverse(name), data)
            self.assertFalse(self.user.address_set.exists(), name)
            self.client.post(reverse(name), {**data, "mobile_number": "9876543210"})
            self.assertEqual(self.user.address_set.count(), 1, name)
            address = self.user.address_set.get()
            self.client.post(reverse("edit_address", args=[address.pk]), data)
            address.refresh_from_db()
            self.assertEqual(address.phone_number, "9876543210")
            address.delete()

    def test_invite_link_fills_the_referral_code(self):
        self.client.logout()
        self.assertContains(self.client.get(reverse("register"), {"ref": "REF123"}), 'value="REF123"')

    def test_admin_pages_do_not_crash_for_visitors_or_missing_items(self):
        for name in ("category_offer", "add_category_offer"):
            self.assertRedirects(self.client.get(reverse(name)), reverse("admin_login"))
        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "pw-Boss-1"))
        for name in ("product_is_listed", "product_is_unlisted", "del_coupon"):
            self.assertEqual(self.client.post(reverse(name, args=[999999])).status_code, 404, name)
        self.assertRedirects(self.client.post(reverse("return_order", args=[999999])), reverse("order"))

    def test_too_many_wrong_passwords_block_that_name_for_a_while(self):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        self.client.logout()
        for page in ("login", "admin_login"):
            for _ in range(5):
                self.client.post(reverse(page), {"username": "asha", "password": "wrong"})
        page = self.client.post(reverse("login"), {"username": "Asha", "password": "wrong"}, follow=True)
        self.assertContains(page, "Too many wrong tries")
        self.client.post(reverse("login"), {"username": "asha", "password": "pw-Asha-1"})
        self.assertNotIn("_auth_user_id", self.client.session)
        cache.clear()
        self.client.post(reverse("login"), {"username": "asha", "password": "pw-Asha-1"})
        self.assertIn("_auth_user_id", self.client.session)

    def test_profile_cannot_take_another_email_or_page_code_as_a_name(self):
        address = reverse("edit_profile", args=[self.customer.pk])
        data = {"first_name": "Asha", "last_name": "Nair", "gender": "F", "phone_number": "9876543210"}
        self.client.post(address, {**data, "email": "somebody@example.com"})
        self.user.refresh_from_db()
        self.assertEqual((self.user.email, self.user.last_name), ("asha@example.com", "Nair"))
        self.client.post(address, {**data, "first_name": "<script>"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Asha")

    def test_address_problems_are_explained(self):
        from accounts.views import address_problem

        good = {
            "first_name": "Asha", "last_name": "K. Nair", "email": "asha@example.com", "house_name": "No. 5, Rose Villa",
            "city": "Kochi", "state": "Kerala", "country": "India", "postal_code": "682001", "mobile_number": "9876543210",
        }
        self.assertEqual(address_problem(good), "")
        for name, value in (
            ("first_name", "A5"), ("last_name", "<b>"), ("email", "abc"), ("house_name", "<script>"), ("city", "K" * 101),
            ("state", "9"), ("country", "=1"), ("postal_code", "68A"), ("mobile_number", "12345"),
        ):
            self.assertTrue(address_problem({**good, name: value}), name)

    def test_the_same_phone_number_cannot_be_used_twice(self):
        from django.db import IntegrityError, transaction

        other = User.objects.create_user("ravi", "ravi@example.com", "pw-Ravi-1")
        other_customer, _ = Customer.objects.get_or_create(user=other)
        other_customer.phone_number = "9876543210"
        other_customer.save()
        address = reverse("edit_profile", args=[self.customer.pk])
        for number in ("9876543210", "919876543210"):
            page = self.client.post(
                address, {"first_name": "Asha", "last_name": "Nair", "gender": "F", "phone_number": number}, follow=True
            )
            self.assertContains(page, "already used by another account")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.phone_number, "")
        self.customer.phone_number = "9876543210"
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.customer.save()

    def test_the_same_address_is_saved_only_once(self):
        data = {
            "first_name": "Asha", "last_name": "K", "email": "asha@example.com", "house_name": "Rose Villa",
            "city": "Kochi", "state": "Kerala", "country": "India", "postal_code": "682001",
            "mobile_number": "9876543210",
        }
        for name in ("add_address", "add_address", "add_address_"):
            self.client.post(reverse(name), {**data, "city": "kochi" if name == "add_address_" else "Kochi"})
        self.assertEqual(self.user.address_set.count(), 1)

    def test_after_saving_an_address_the_customer_returns_to_the_right_page(self):
        data = {
            "first_name": "Asha", "last_name": "K", "email": "asha@example.com", "city": "Kochi", "state": "Kerala",
            "country": "India", "postal_code": "682001", "mobile_number": "9876543210",
        }
        saved = self.client.post(reverse("add_address"), {**data, "house_name": "One"})
        self.assertRedirects(saved, reverse("address"))
        saved = self.client.post(reverse("add_address"), {**data, "house_name": "Two", "next": "checkout"})
        self.assertRedirects(saved, reverse("checkout"), fetch_redirect_response=False)

    def test_the_same_colour_and_size_are_added_only_once(self):
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from admin_app.models import Category, Product, ProductColorImage, ProductSize

        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "pw-Boss-1"))
        product = Product.objects.create(name="Dress", description="Soft dress", price=500, sku="D-1", category=Category.objects.create(name="Women"))
        colour = ProductColorImage.objects.create(product=product, color="Red", image1="a.jpg", image2="a.jpg", image3="a.jpg", image4="a.jpg")
        picture = BytesIO()
        Image.new("RGB", (400, 400), "pink").save(picture, "JPEG")
        photos = {f"image{n}": SimpleUploadedFile("a.jpg", picture.getvalue()) for n in range(1, 5)}
        page = self.client.post(reverse("product_image"), {"product": product.pk, "color": "red", **photos}, follow=True)
        self.assertContains(page, "already has the colour")
        for size in ("M", "m", " M "):
            self.client.post(reverse("product_size"), {"product_color": colour.pk, "size": size, "quantity": "3"})
        self.assertEqual(ProductSize.objects.filter(productcolor=colour).count(), 1)


class SmartSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        women = Category.objects.create(name="Women")
        jewels = Category.objects.create(name="Accessories")
        studio = Brand.objects.create(name="Studio")
        cls.products = {}
        for name, category, colour, text in (
            ("Floral Dress", women, "Red", "A light summer dress"),
            ("Leather Jacket", women, "Brown", "Looks good when wearing a dress"),
            ("Stone Necklace", jewels, "Green", "Earrings for weddings are included"),
        ):
            product = Product.objects.create(name=name, category=category, brand=studio, price=100, sku=name, description=text)
            ProductColorImage.objects.create(product=product, color=colour, image1="x.jpg", image2="x.jpg", image3="x.jpg", image4="x.jpg")
            cls.products[name] = product

    def found(self, text, **more):
        page = self.client.get(reverse("shop_page"), {"search": text, **more})
        self.assertEqual(page.status_code, 200)
        return [item.product.name for item in page.context["products_color"]]

    def test_name_comes_before_description(self):
        self.assertEqual(self.found("dress"), ["Floral Dress", "Leather Jacket"])
        self.assertEqual(self.found("dress", ordering="-name"), ["Leather Jacket", "Floral Dress"])

    def test_spelling_mistakes_still_find_the_product(self):
        for text, name in (("neklace", "Stone Necklace"), ("jaket", "Leather Jacket"), ("floral dres", "Floral Dress"), ("lether jaket", "Leather Jacket")):
            self.assertEqual(self.found(text)[:1], [name], text)

    def test_plurals_and_t_shirts(self):
        from accounts.search import _words

        self.assertEqual(_words("Dresses watches shirts jeans dress"), ["dress", "watch", "shirt", "jean", "dress"])
        for text in ("tshirt", "T Shirts", "t-shirt"):
            self.assertEqual(_words(text), ["t-shirt"], text)
        self.assertEqual(self.found("dresses")[:1], ["Floral Dress"])
        self.assertEqual(self.found("necklaces"), ["Stone Necklace"])
        self.assertNotIn("Leather Jacket", self.found("earings"))

    def test_every_word_must_match_in_any_part(self):
        self.assertEqual(self.found("green necklace"), ["Stone Necklace"])
        self.assertEqual(self.found("women studio brown"), ["Leather Jacket"])
        self.assertEqual(self.found("green dress"), [])

    def test_nonsense_and_signs_are_safe(self):
        for text in ("xqzwv", "%", "'; --", "a" * 300):
            self.assertEqual(self.found(text), [], text)
        self.assertEqual(len(self.found("  ")), 3)

    def test_deleted_products_are_not_found(self):
        ProductColorImage.objects.filter(product=self.products["Stone Necklace"]).update(is_deleted=True)
        self.assertEqual(self.found("necklace"), [])
        self.assertEqual(self.client.get(reverse("autocomplete_suggestions"), {"query": "neck"}).json()["products"], [])

    def test_ideas_while_typing_understand_mistakes(self):
        answer = self.client.get(reverse("autocomplete_suggestions"), {"query": "neklace"}).json()
        self.assertEqual([product["name"] for product in answer["products"]], ["Stone Necklace"])
