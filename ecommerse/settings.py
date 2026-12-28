
"""
Django settings for ecommerse project.
"""

from decimal import Decimal
from pathlib import Path
import os

from decouple import config


# --------------------------------------------------
# BASE CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config("SECRET_KEY")

DEBUG = config("DEBUG", cast=bool, default=False)

ALLOWED_HOSTS = [
    host.strip()
    for host in config(
        "ALLOWED_HOSTS",
        default="127.0.0.1,localhost,saram.site",
    ).split(",")
    if host.strip()
]


# --------------------------------------------------
# SECURITY
# --------------------------------------------------

CORS_ALLOW_ALL_ORIGINS = False

CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in config(
        "CORS_ALLOWED_ORIGINS",
        default=(
            "https://saram.site,"
            "http://127.0.0.1:8000,"
            "http://localhost:8000"
        ),
    ).split(",")
    if origin.strip()
]

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in config(
        "CSRF_TRUSTED_ORIGINS",
        default=(
            "https://saram.site,"
            "http://127.0.0.1:8000,"
            "http://localhost:8000"
        ),
    ).split(",")
    if origin.strip()
]

SECURE_SSL_REDIRECT = config(
    "SECURE_SSL_REDIRECT",
    cast=bool,
    default=False,
)

SESSION_COOKIE_SECURE = config(
    "SESSION_COOKIE_SECURE",
    cast=bool,
    default=False,
)

CSRF_COOKIE_SECURE = config(
    "CSRF_COOKIE_SECURE",
    cast=bool,
    default=False,
)

SECURE_HSTS_SECONDS = config(
    "SECURE_HSTS_SECONDS",
    cast=int,
    default=0,
)

SECURE_HSTS_INCLUDE_SUBDOMAINS = config(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS",
    cast=bool,
    default=False,
)

SECURE_HSTS_PRELOAD = config(
    "SECURE_HSTS_PRELOAD",
    cast=bool,
    default=False,
)

SECURE_CONTENT_TYPE_NOSNIFF = True

SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"


# --------------------------------------------------
# DATE AND TIME
# --------------------------------------------------

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True
USE_TZ = True

DATE_FORMAT = "m-d-Y"
TIME_FORMAT = "H:i:s"
DATETIME_FORMAT = "Y-m-d H:i:s"


# --------------------------------------------------
# DJANGO SITES
# --------------------------------------------------

SITE_ID = 3


# --------------------------------------------------
# APPLICATIONS
# --------------------------------------------------

INSTALLED_APPS = [
    "corsheaders",

    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django.contrib.postgres",
    "django.contrib.sites",

    "accounts.apps.AccountsConfig",
    "admin_app",
    "cart_app",

    "crispy_forms",
    "crispy_bootstrap4",

    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
]


# --------------------------------------------------
# GOOGLE LOGIN
# --------------------------------------------------

SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "APP": {
            "client_id": config("GOOGLE_CLIENT_ID"),
            "secret": config("GOOGLE_CLIENT_SECRET"),
            "key": "",
        },
        "SCOPE": [
            "profile",
            "email",
        ],
        "AUTH_PARAMS": {
            "access_type": "online",
            # Always let the customer choose which Google account to use.
            "prompt": "select_account",
        },
    }
}
SOCIALACCOUNT_LOGIN_ON_GET = False

AUTHENTICATION_BACKENDS = (
    # First, so that it can stop endless password guessing
    "accounts.login_limit.LoginLimitBackend",
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
)

ACCOUNT_ADAPTER = "accounts.adapters.RegistrationAccountAdapter"
SOCIALACCOUNT_ADAPTER = "accounts.adapters.RegistrationSocialAccountAdapter"
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
SOCIALACCOUNT_EMAIL_VERIFICATION = "mandatory"

LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"

REGISTRATION_OTP_EXPIRY_SECONDS = config(
    "REGISTRATION_OTP_EXPIRY_SECONDS",
    default=300,
    cast=int,
)
REGISTRATION_OTP_MAX_ATTEMPTS = config(
    "REGISTRATION_OTP_MAX_ATTEMPTS",
    default=5,
    cast=int,
)
REGISTRATION_OTP_RESEND_COOLDOWN_SECONDS = config(
    "REGISTRATION_OTP_RESEND_COOLDOWN_SECONDS",
    default=60,
    cast=int,
)
REGISTRATION_OTP_MAX_SENDS = config(
    "REGISTRATION_OTP_MAX_SENDS",
    default=4,
    cast=int,
)
PENDING_REGISTRATION_EXPIRY_SECONDS = config(
    "PENDING_REGISTRATION_EXPIRY_SECONDS",
    default=86400,
    cast=int,
)
PASSWORD_RESET_OTP_EXPIRY_SECONDS = config(
    "PASSWORD_RESET_OTP_EXPIRY_SECONDS",
    default=300,
    cast=int,
)
PASSWORD_RESET_MAX_ATTEMPTS = config(
    "PASSWORD_RESET_MAX_ATTEMPTS",
    default=5,
    cast=int,
)
PASSWORD_RESET_RESEND_COOLDOWN_SECONDS = config(
    "PASSWORD_RESET_RESEND_COOLDOWN_SECONDS",
    default=60,
    cast=int,
)
PASSWORD_RESET_MAX_SENDS = config(
    "PASSWORD_RESET_MAX_SENDS",
    default=4,
    cast=int,
)
PASSWORD_RESET_CHALLENGE_EXPIRY_SECONDS = config(
    "PASSWORD_RESET_CHALLENGE_EXPIRY_SECONDS",
    default=900,
    cast=int,
)


# --------------------------------------------------
# MIDDLEWARE
# --------------------------------------------------

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "accounts.registration_middleware.LocalAddressMiddleware",

    "corsheaders.middleware.CorsMiddleware",

    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "accounts.registration_middleware.VerifiedAccountMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",

    "allauth.account.middleware.AccountMiddleware",
]


# --------------------------------------------------
# URL CONFIGURATION
# --------------------------------------------------

ROOT_URLCONF = "ecommerse.urls"

WSGI_APPLICATION = "ecommerse.wsgi.application"
ASGI_APPLICATION = "ecommerse.asgi.application"


# --------------------------------------------------
# TEMPLATES
# --------------------------------------------------

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [
            BASE_DIR / "accounts" / "templates",
            BASE_DIR / "admin_app" / "templates",
            BASE_DIR / "cart_app" / "templates",
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context_processor.default",
            ],
        },
    },
]


# --------------------------------------------------
# DATABASE
# --------------------------------------------------

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config("DATABASE_NAME"),
        "USER": config("DATABASE_USER"),
        "PASSWORD": config("DATABASE_PASSWORD"),
        "HOST": config("DATABASE_HOST", default="localhost"),
        "PORT": config("DATABASE_PORT", default="5432"),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }
}


# --------------------------------------------------
# PASSWORD VALIDATION
# --------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "MinimumLengthValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "CommonPasswordValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "NumericPasswordValidator"
        ),
    },
]


# --------------------------------------------------
# STRIPE
# --------------------------------------------------

STRIPE_PUBLISHABLE_KEY = config("STRIPE_PUBLISHABLE_KEY")
STRIPE_SECRET_KEY = config("STRIPE_SECRET_KEY")
# STRIPE_PUBLISHABLE_KEY = config("STRIPE_PUBLISHABLE_KEY", default="")
# STRIPE_SECRET_KEY = config("STRIPE_SECRET_KEY", default="")
STRIPE_WEBHOOK_SECRET = config("STRIPE_WEBHOOK_SECRET", default="")

# How many rupees equal one US dollar. Used only for "Stripe USD" payments.
USD_INR_RATE = config("USD_INR_RATE", default="90", cast=Decimal)

# --------------------------------------------------
# LEGACY RAZORPAY
# --------------------------------------------------

RAZORPAY_KEY_ID = config(
    "RAZORPAY_KEY_ID",
    default=""
)

RAZORPAY_KEY_SECRET = config(
    "RAZORPAY_KEY_SECRET",
    default=""
)


# --------------------------------------------------
# STATIC FILES
# --------------------------------------------------

STATIC_URL = "/static/"

STATIC_ROOT = BASE_DIR / "static"

STATICFILES_DIRS = [
    BASE_DIR / "cart_app" / "static",
    BASE_DIR / "accounts" / "static",
    BASE_DIR / "admin_app" / "static",
]


# --------------------------------------------------
# MEDIA FILES
# --------------------------------------------------

MEDIA_URL = "/media/"

MEDIA_ROOT = BASE_DIR / "media"


# --------------------------------------------------
# EMAIL
# --------------------------------------------------

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"

EMAIL_HOST = config("EMAIL_HOST")
EMAIL_PORT = config("EMAIL_PORT", cast=int)
EMAIL_USE_TLS = config("EMAIL_USE_TLS", cast=bool)
EMAIL_HOST_USER = config("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD")

EMAIL_DEBUG = config(
    "EMAIL_DEBUG",
    default=False,
    cast=bool,
)


# --------------------------------------------------
# PDFKIT
# --------------------------------------------------

PDFKIT_CONFIG = {
    "wkhtmltopdf": config(
        "WKHTMLTOPDF_PATH",
        default=(
            r"C:\Program Files\wkhtmltopdf\bin\wkhtmltopdf.exe"
            if os.name == "nt"
            else "/usr/bin/wkhtmltopdf"
        ),
    ),
}


# --------------------------------------------------
# DEFAULTS
# --------------------------------------------------

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CRISPY_TEMPLATE_PACK = "bootstrap4"
