
from django.db import models
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.crypto import get_random_string
from geopy.geocoders import Nominatim  # type: ignore

# Create your models here.
geocoder = Nominatim(user_agent="Sarahm")


class Address(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    first_name = models.CharField(max_length=200, default=None)
    last_name = models.CharField(max_length=200, default=None)
    email = models.EmailField(default="shop@example.com")
    house_name = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    street_name = models.CharField(max_length=255)
    postal_code = models.CharField(max_length=20)
    country = models.CharField(max_length=100)
    phone_number = models.CharField(max_length=12)
    is_deleted = models.BooleanField(default=False, blank=True, null=True)

    def __str__(self):
        return f"{self.user.username}:{self.house_name}"


class DeliveryCharge(models.Model):
    city = models.CharField(max_length=100, unique=True)
    charge = models.DecimalField(max_digits=10, decimal_places=2)

    def __str__(self):
        return f"{self.city}: {self.charge}"


class Customer(models.Model):
    GENDER_CHOICES = [
        ("M", "Male"),
        ("F", "Female"),
        ("O", "Other"),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE)
    dob = models.DateField(null=True)
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES)
    phone_number = models.CharField(max_length=15)
    referral_code = models.CharField(
        max_length=20, unique=True, blank=True, null=True
    )
    referral_count = models.IntegerField(default=0)
    referred_person = models.CharField(max_length=20, blank=True, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["phone_number"],
                condition=~models.Q(phone_number=""),
                name="customer_phone_uniq",
            ),
        ]

    def __str__(self):
        return self.user.username


class User_profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    is_verified = models.BooleanField(default=False)

    def __str__(self) -> str:
        return f"{self.user.id} - {self.user.username}"


class PendingRegistration(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        EMAIL_FAILED = "email_failed", "Email delivery failed"
        EXPIRED = "expired", "Expired"
        LOCKED = "locked", "Locked"
        COMPLETED = "completed", "Completed"

    username = models.CharField(max_length=150, unique=True)
    normalized_email = models.EmailField(max_length=254, unique=True)
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    password_hash = models.CharField(max_length=128)
    referral_code = models.CharField(max_length=20, blank=True)
    otp_digest = models.CharField(max_length=64, blank=True)
    otp_expires_at = models.DateTimeField(null=True, blank=True)
    otp_attempts = models.PositiveSmallIntegerField(default=0)
    otp_send_count = models.PositiveSmallIntegerField(default=0)
    otp_last_sent_at = models.DateTimeField(null=True, blank=True)
    registration_expires_at = models.DateTimeField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    user = models.OneToOneField(
        User,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="completed_registration",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["status", "registration_expires_at"],
                name="accounts_p_status_00abc1_idx",
            ),
        ]

    def __str__(self):
        return f"Pending registration {self.pk}"


class PasswordResetChallenge(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        EMAIL_FAILED = "email_failed", "Email delivery failed"
        VERIFIED = "verified", "Verified"
        LOCKED = "locked", "Locked"
        EXPIRED = "expired", "Expired"
        COMPLETED = "completed", "Completed"

    normalized_email = models.EmailField(max_length=254)

    user = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="password_reset_challenges",
    )

    otp_digest = models.CharField(max_length=64, blank=True)
    otp_expires_at = models.DateTimeField(null=True, blank=True)

    otp_attempts = models.PositiveSmallIntegerField(default=0)
    otp_send_count = models.PositiveSmallIntegerField(default=0)
    otp_last_sent_at = models.DateTimeField(null=True, blank=True)

    challenge_expires_at = models.DateTimeField()

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    verified_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["status", "challenge_expires_at"],
                name="accounts_pr_status_exp_idx",
            ),
            models.Index(
                fields=["normalized_email", "created_at"],
                name="accounts_pr_email_created_idx",
            ),
        ]

    def is_expired(self, now=None):
        from django.utils import timezone

        now = now or timezone.now()
        return (
            self.status in {
                self.Status.EXPIRED,
                self.Status.COMPLETED,
                self.Status.LOCKED,
            }
            or self.challenge_expires_at <= now
        )

    def is_verified_for_reset(self, now=None):
        from django.utils import timezone

        now = now or timezone.now()
        return (
            self.status == self.Status.VERIFIED
            and self.verified_at is not None
            and self.challenge_expires_at > now
        )

    def __str__(self):
        return f"Password reset challenge {self.pk}"


@receiver(post_save, sender=User)
def Create_User_Customer(sender, instance, created, **kwargs):
    if created:
        Customer.objects.create(user=instance)
        print("customer created successfully!!")


@receiver(post_save, sender=Customer)
def generate_referral_code(sender, instance, created, **kwargs):
    if created:
        if not instance.referral_code:
            referral_code = "REF"
            referral_code += get_random_string(
                5, "IJKLMOZ0123456789"
            )

            while Customer.objects.filter(
                referral_code=referral_code
            ).exists():
                referral_code = "REF" + get_random_string(
                    5, "IJKLMOZ0123456789"
                )

            instance.referral_code = referral_code
            instance.save()
