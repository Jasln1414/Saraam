import hashlib
import hmac
import logging
import re
import secrets
from urllib.parse import urlencode
from .invoice_pdf import build_invoice_pdf
from .models import *
from cart_app.models import *
from admin_app.models import *
from collections import Counter
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.core.mail import send_mail
from datetime import datetime, timedelta
from django.contrib import messages
from django.conf import settings
from django.db.models import Q 
from django.contrib.auth.models import User
from django.shortcuts import render, redirect
from django.http import Http404, JsonResponse
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth import logout, update_session_auth_hash
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.shortcuts import render, get_object_or_404
from admin_app.models import ProductColorImage
from cart_app.models import  User_Cart, CartItem
from django.db.models import Case, DecimalField, ExpressionWrapper, F, IntegerField, Q, When
from django.urls import reverse
from .search import search_product_ids
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from django.template.loader import render_to_string

# Import your models
from cart_app.models import OrderItem, Customer, ProductColorImage  # Update model imports as needed


PRODUCT_PER_PAGE = 9
logger = logging.getLogger(__name__)

def clear_coupon_session(request):
    if request.session.get("coupon_applied", False):
        del request.session["coupon_applied"]
        del request.session["coupon_name"]
        del request.session["coupon_discount_percentage"]
        del request.session["discounted_price"]
        messages.warning(request, "Coupon has been removed due to changes in the cart.")


def generate_otp_and_send_email(email):
    otp = f"{1000 + secrets.randbelow(9000)}"
    otp_generated_at = timezone.now().isoformat()
    sent = send_mail(
        subject="Your OTP for verification",
        message=f"Your OTP for verification is: {otp}",
        from_email=settings.EMAIL_HOST_USER,
        recipient_list=[email],
        fail_silently=False,
    )
    if sent != 1:
        raise RuntimeError("Email backend did not accept the message.")
    return otp, otp_generated_at


def _password_reset_digest(challenge, otp):
    payload = f"password-reset:{challenge.pk}:{challenge.otp_send_count}:{otp}".encode(
        "utf-8"
    )
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()


def _issue_password_reset_otp(challenge, now):
    # Wrong attempts are not cleared here: asking for a new code must not
    # give extra guesses.
    otp = f"{secrets.randbelow(1000000):06d}"
    challenge.otp_send_count += 1
    challenge.otp_digest = _password_reset_digest(challenge, otp)
    challenge.otp_expires_at = now + timedelta(
        seconds=getattr(settings, "PASSWORD_RESET_OTP_EXPIRY_SECONDS", 300)
    )
    challenge.otp_last_sent_at = now
    challenge.status = PasswordResetChallenge.Status.PENDING
    challenge.save(
        update_fields=[
            "otp_send_count",
            "otp_digest",
            "otp_expires_at",
            "otp_last_sent_at",
            "status",
            "updated_at",
        ]
    )
    return otp


def _send_password_reset_otp(challenge):
    now = timezone.now()
    otp = _issue_password_reset_otp(challenge, now)
    try:
        sent = send_mail(
            subject="Your OTP for password reset",
            message=f"Your OTP for password reset is: {otp}",
            from_email=settings.EMAIL_HOST_USER,
            recipient_list=[challenge.normalized_email],
            fail_silently=False,
        )
        if sent != 1:
            raise RuntimeError("Email backend did not accept the message.")
        return True
    except Exception:
        challenge.otp_digest = ""
        challenge.otp_expires_at = None
        challenge.otp_last_sent_at = None  # let the customer retry straight away
        challenge.status = PasswordResetChallenge.Status.EMAIL_FAILED
        challenge.save(
            update_fields=[
                "otp_digest",
                "otp_expires_at",
                "otp_last_sent_at",
                "status",
                "updated_at",
            ]
        )
        logger.warning("Password reset verification email delivery failed.")
        return False


def _get_password_reset_challenge(request):
    challenge_id = request.session.get("password_reset_challenge_id")
    if not challenge_id:
        return None
    return PasswordResetChallenge.objects.filter(pk=challenge_id).first()


PASSWORD_RESET_LOCKED_MESSAGE = (
    "Too many password reset attempts. Please try again in 15 minutes."
)


@never_cache
def verify_email(request):
    if request.user.is_authenticated:
        return redirect("index")

    if request.method == "POST":
        Status = PasswordResetChallenge.Status
        now = timezone.now()
        resend = request.POST.get("action") == "resend"

        if resend:
            current = _get_password_reset_challenge(request)
            if current is None:
                messages.error(request, "Please start the password reset process again.")
                return redirect("verify_email")
            email = current.normalized_email
        else:
            email = request.POST.get("email", "").strip().casefold()
            try:
                validate_email(email)
                if len(email) > 254:
                    raise ValidationError("Email is too long.")
            except ValidationError:
                messages.error(request, "Please enter a valid email address.")
                return redirect("verify_email")

        with transaction.atomic():
            # Locking the user stops two requests from each getting a new challenge.
            user = User.objects.select_for_update().filter(email__iexact=email).first()
            challenges = PasswordResetChallenge.objects.select_for_update()

            if resend:
                challenge = challenges.get(pk=current.pk)
                if challenge.status in {Status.LOCKED, Status.COMPLETED}:
                    messages.error(
                        request, "This password reset challenge cannot be reused."
                    )
                    return redirect("verify_email")
                if challenge.is_expired(now):
                    challenge.status = Status.EXPIRED
                    challenge.save(update_fields=["status", "updated_at"])
                    messages.error(request, "This password reset challenge has expired.")
                    return redirect("verify_email")
            else:
                challenge = (
                    challenges.filter(
                        normalized_email=email, challenge_expires_at__gt=now
                    )
                    .exclude(status__in=[Status.COMPLETED, Status.EXPIRED])
                    .order_by("-id")
                    .first()
                )
                # A locked challenge blocks new ones until it expires.
                if challenge and challenge.status == Status.LOCKED:
                    messages.error(request, PASSWORD_RESET_LOCKED_MESSAGE)
                    return redirect("verify_email")
                if challenge is None:
                    lifetime = getattr(
                        settings, "PASSWORD_RESET_CHALLENGE_EXPIRY_SECONDS", 900
                    )
                    challenge = PasswordResetChallenge.objects.create(
                        normalized_email=email,
                        user=user,
                        challenge_expires_at=now + timedelta(seconds=lifetime),
                        status=Status.PENDING,
                    )

            if user and challenge.user_id is None:
                challenge.user = user
                challenge.save(update_fields=["user", "updated_at"])

            if challenge.otp_send_count >= getattr(settings, "PASSWORD_RESET_MAX_SENDS", 4):
                challenge.status = Status.LOCKED
                challenge.save(update_fields=["status", "updated_at"])
                messages.error(request, PASSWORD_RESET_LOCKED_MESSAGE)
                return redirect("verify_email")

            cooldown = getattr(settings, "PASSWORD_RESET_RESEND_COOLDOWN_SECONDS", 60)
            if (
                challenge.otp_last_sent_at
                and (now - challenge.otp_last_sent_at).total_seconds() < cooldown
            ):
                request.session["password_reset_challenge_id"] = challenge.pk
                messages.error(request, "Please wait before requesting another OTP.")
                return redirect("verify_otp")

            if user is None:
                # Behave the same for unknown emails, so this page does not
                # reveal who has an account. No email is sent.
                _issue_password_reset_otp(challenge, now)
            elif not _send_password_reset_otp(challenge):
                messages.error(
                    request,
                    "We could not send a verification email. Please try again later.",
                )
                return redirect("verify_email")

            request.session["password_reset_challenge_id"] = challenge.pk
            request.session.pop("verifyotp", None)
            return redirect("verify_otp")

    return render(request, "pass_reset/verify_email.html")


@never_cache
def verify_otp(request):
    challenge = _get_password_reset_challenge(request)
    if challenge is None:
        messages.error(request, "Please start the password reset process again.")
        return redirect("verify_email")

    if request.method == "POST":
        now = timezone.now()
        with transaction.atomic():
            challenge = (
                PasswordResetChallenge.objects.select_for_update()
                .get(pk=challenge.pk)
            )
            if challenge.status in {
                PasswordResetChallenge.Status.LOCKED,
                PasswordResetChallenge.Status.COMPLETED,
                PasswordResetChallenge.Status.EXPIRED,
            }:
                messages.error(
                    request,
                    "This password reset challenge is no longer valid.",
                )
                return redirect("verify_email")
            if challenge.is_expired(now):
                challenge.status = PasswordResetChallenge.Status.EXPIRED
                challenge.save(update_fields=["status", "updated_at"])
                messages.error(request, "This password reset challenge has expired.")
                return redirect("verify_email")
            if not challenge.otp_expires_at or challenge.otp_expires_at <= now:
                messages.error(request, "OTP has expired. Please request another OTP.")
                return redirect("verify_otp")

            otp_digits = [request.POST.get(f"otp{i}", "") for i in range(1, 7)]
            if any(len(digit) != 1 or not digit.isdigit() for digit in otp_digits):
                messages.error(request, "Invalid OTP format, please try again.")
                return redirect("verify_otp")

            max_attempts = getattr(settings, "PASSWORD_RESET_MAX_ATTEMPTS", 5)
            if challenge.otp_attempts >= max_attempts:
                challenge.status = PasswordResetChallenge.Status.LOCKED
                challenge.save(update_fields=["status", "updated_at"])
                messages.error(request, PASSWORD_RESET_LOCKED_MESSAGE)
                return redirect("verify_email")

            entered_otp = "".join(otp_digits)
            expected_digest = _password_reset_digest(challenge, entered_otp)
            if not hmac.compare_digest(challenge.otp_digest, expected_digest):
                challenge.otp_attempts += 1
                if challenge.otp_attempts >= max_attempts:
                    challenge.status = PasswordResetChallenge.Status.LOCKED
                    challenge.save(
                        update_fields=["otp_attempts", "status", "updated_at"]
                    )
                    messages.error(request, PASSWORD_RESET_LOCKED_MESSAGE)
                    return redirect("verify_email")
                challenge.save(update_fields=["otp_attempts", "updated_at"])
                messages.error(request, "Incorrect OTP, please try again.")
                return redirect("verify_otp")

            challenge.status = PasswordResetChallenge.Status.VERIFIED
            challenge.verified_at = now
            challenge.otp_digest = ""
            challenge.otp_expires_at = None
            challenge.save(
                update_fields=[
                    "status",
                    "verified_at",
                    "otp_digest",
                    "otp_expires_at",
                    "updated_at",
                ]
            )
            # Only the browser that entered the code may set the new password.
            request.session["verifyotp"] = challenge.pk
            return redirect("reset_pass")

    seconds_left = 0
    if challenge.otp_expires_at:
        seconds_left = max(
            0, int((challenge.otp_expires_at - timezone.now()).total_seconds())
        )
    return render(
        request,
        "pass_reset/verify_otp.html",
        {"email": challenge.normalized_email, "seconds_left": seconds_left},
    )


@never_cache
def reset_pass(request):
    challenge = _get_password_reset_challenge(request)
    if (
        challenge is None
        or request.session.get("verifyotp") != challenge.pk
        or not challenge.is_verified_for_reset(timezone.now())
    ):
        messages.error(
            request,
            "You must successfully verify the password reset challenge first.",
        )
        return redirect("verify_email")

    if request.method == "POST":
        new_password = request.POST.get("newpassword")
        confirm_password = request.POST.get("confirmpassword")

        if new_password != confirm_password:
            messages.error(request, "The passwords do not match")
            return redirect("reset_pass")

        try:
            validate_password(new_password)
        except ValidationError as e:
            messages.error(request, ", ".join(e))
            return redirect("reset_pass")

        user = challenge.user
        if user is None:
            messages.error(request, "User does not exist")
            return redirect("reset_pass")
        with transaction.atomic():
            locked_challenge = PasswordResetChallenge.objects.select_for_update().get(
                pk=challenge.pk
            )
            if not locked_challenge.is_verified_for_reset(timezone.now()):
                messages.error(request, "This password reset challenge is no longer valid.")
                return redirect("verify_email")
            user.set_password(confirm_password)
            user.save(update_fields=["password"])
            locked_challenge.status = PasswordResetChallenge.Status.COMPLETED
            locked_challenge.completed_at = timezone.now()
            locked_challenge.otp_digest = ""
            locked_challenge.otp_expires_at = None
            locked_challenge.save(
                update_fields=[
                    "status",
                    "completed_at",
                    "otp_digest",
                    "otp_expires_at",
                    "updated_at",
                ]
            )
        request.session.pop("password_reset_challenge_id", None)
        request.session.pop("verifyotp", None)
        messages.success(request, "Password reset successfully")
        return redirect("login")

    return render(request, "pass_reset/reset_pass.html")


@never_cache
def log_out(request):
    logout(request)
    return redirect("index")

#xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx LOG IN SECTION END XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX

#!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!USER INTERFACE PRODUCT SIDE!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!1111111


SIZE_ORDER = ["XS", "S", "M", "L", "XL", "XXL", "XXXL"]


def filter_choices():
    """Choices for the dropdowns at the top of the home and shop pages."""
    listed = {"is_listed": True, "is_deleted": False}
    sizes = {size.strip().upper() for size in ProductSize.objects.filter(**listed).values_list("size", flat=True)}
    # "Blue" and "BLUE" are the same colour to a customer
    colors = {color.strip().capitalize() for color in ProductColorImage.objects.filter(**listed).values_list("color", flat=True) if color}
    return {
        "categories": Category.objects.filter(**listed).order_by("name"),
        "brands": Brand.objects.filter(**listed).order_by("name"),
        "sizes": sorted(filter(None, sizes), key=lambda s: (SIZE_ORDER.index(s) if s in SIZE_ORDER else len(SIZE_ORDER), s)),
        "colors": sorted(colors),
    }


def clothes_first(products):
    """Take turns between Women, Men and Baby, then show accessories and watches."""
    section_of = {name.lower(): section for section, names in SHOP_SECTIONS.items() for name in names}
    turns = Counter()
    ranked = []
    for product in products:
        section = section_of.get(product.product.category.name.strip().lower(), "other")
        order = ["women", "men", "baby", "other", "accessories"].index(section)
        ranked.append(((section == "accessories", turns[section], order), product))
        turns[section] += 1
    return [product for _, product in sorted(ranked, key=lambda pair: pair[0])]


def section_cards(products):
    """A photo and the number of styles for each shop section that has products."""
    cards = []
    for section, names in SHOP_SECTIONS.items():
        names = {name.lower() for name in names}
        found = [p for p in products if p.product.category.name.strip().lower() in names]
        if found:
            cards.append({"key": section, "photo": found[0].image1.url, "count": len(found)})
    return cards


@never_cache
def index(request):
    # Everyone sees the products, clothes first and newest first, whether logged in or not
    products_color = (
        ProductColorImage.objects.filter(product__is_deleted=False, is_deleted=False)
        .select_related("product__category", "product__brand")
        .order_by("-id")
    )
    products = clothes_first(products_color)
    return render(
        request,
        "index.html",
        {"products_color": products, "filters": filter_choices(), "sections": section_cards(products)},
    )


@never_cache
def product_detail(request, product_id):
    # Fetch the product color variant based on the product_id
    products_color = get_object_or_404(ProductColorImage, id=product_id)
    # Fetch all color variants for the product
    product_colors = products_color.product.color_image.all()
    
    # Fetch the category of the current product
    product_category = products_color.product.category
    print(product_category)
    # Fetch related products within the same category, excluding the current one
    related_product = ProductColorImage.objects.filter(
        Q(product__category=product_category) & Q(is_listed=True)
    ).exclude(id=product_id)
    # Fetch product sizes related to the current product color image
    product_sizes = products_color.size.all()  # Access sizes related to the product color image
    # Initialize cart count
    cart_count = 0
    if request.user.is_authenticated:
        try:
            user_cart = User_Cart.objects.get(customer__user=request.user)
            cart_count = CartItem.objects.filter(user_cart=user_cart).count()
        except User_Cart.DoesNotExist:
            pass
    # Calculate the offer percentage based on the `percentage` field
    products_with_percentage = Product.objects.annotate(
        offer_percentage=ExpressionWrapper(
            (F('price') - (F('price') * (F('percentage') / 100))),
            output_field=DecimalField(max_digits=10, decimal_places=2)
        )
    )
# Define color mapping
    color_map = {
        'Red': '#FF0000',
        'Green': '#00FF00',
        'Blue': '#0000FF',
        'Yellow': '#FFFF00',
        'Cyan': '#00FFFF',
        'Magenta': '#FF00FF',
        'Black': '#000000',
        'White': '#FFFFFF',
        'Gray': '#808080',
        'Purple': '#800080',
        'Orange': '#FFA500',
        'Pink': '#FFC0CB',
        # Add more colors as needed
    }
    
    for color in product_colors:
        color.color_code = color_map.get(color.color, '#ffffff')  # Default to white if not found

    # Prepare context for rendering the template
    context = {
        "products_color": products_color,
        "product_colors": product_colors,
        "product_sizes": product_sizes,
        "related_product": related_product,
        'cart_count': cart_count,
        'products_with_percentage': products_with_percentage,
        'products': Product.objects.filter(is_listed=True).distinct()
    }
    
    return render(request, "product_detail.html", context)
from django.db.models import Q



def autocomplete_suggestions(request):
    query = request.GET.get('query', '').strip()
    suggestions = {
        'products': [],
        'brands': [],
        'categories': []
    }
    
    if query:
        # Get product suggestions
        found_ids = search_product_ids(query)
        shown = Product.objects.filter(
            pk__in=found_ids, is_deleted=False, is_listed=True,
            color_image__is_deleted=False, color_image__is_listed=True,
        ).distinct().in_bulk()
        products = [shown[pk] for pk in found_ids if pk in shown][:3]
        suggestions['products'] = [{'id': product.id, 'name': product.name} for product in products]
        
        # Get brand suggestions
        brands = Brand.objects.filter(name__icontains=query, is_deleted=False, is_listed=True)[:3]
        suggestions['brands'] = [{'id': brand.id, 'name': brand.name} for brand in brands]
        
        # Get category suggestions
        categories = Category.objects.filter(name__icontains=query, is_deleted=False, is_listed=True)[:3]
        suggestions['categories'] = [{'id': category.id, 'name': category.name} for category in categories]
    
    return JsonResponse(suggestions)




# Navbar sections and the category names that belong to each one
SHOP_SECTIONS = {
    "women": ["Women", "Womens", "Women's", "Women\u2019s"],
    "men": ["Men", "Mens", "Men's", "Men\u2019s"],
    "baby": ["Baby", "Babies", "Kid", "Kids", "Kid's", "Kid\u2019s"],
    "accessories": ["Accessories", "Accessory", "Watches", "Watch"],
}


@never_cache
def shop_page(request):
    # Section chosen in the navbar (Women, Men, Baby, Accessories)
    section = request.GET.get("section", "").lower()
    # Get filters and search query from request
    search_query = request.GET.get("search", "")
    min_price = request.GET.get("min_price")
    max_price = request.GET.get("max_price")
    ordering = request.GET.get("ordering") or ("best" if search_query.strip() else "name")
    # A dropdown left on "All" sends an empty value, which means no filter
    selected_category_ids = [value for value in request.GET.getlist("category") if value.isdecimal()]
    selected_brand_ids = [value for value in request.GET.getlist("brand") if value.isdecimal()]
    selected_color_ids = [value.strip().capitalize() for value in request.GET.getlist("color") if value.strip()]
    selected_sizes = [value.strip().upper() for value in request.GET.getlist("size") if value.strip()]

    # Base queryset for products, filtering out deleted categories and colors
    products_color = ProductColorImage.objects.filter(
        Q(product__category__is_deleted=False) & Q(is_deleted=False)
    )

    # Search in names, brands, categories, colours and descriptions, also with spelling mistakes
    found_ids = search_product_ids(search_query) if search_query.strip() else None
    if found_ids is not None:
        products_color = products_color.filter(product_id__in=found_ids)

    # Apply price range filters if provided
    if min_price:
        try:
            min_price = float(min_price)
        except ValueError:
            min_price = None
    if max_price:
        try:
            max_price = float(max_price)
        except ValueError:
            max_price = None

    if min_price is not None and max_price is not None:
        products_color = products_color.annotate(
            calculated_offer_price=ExpressionWrapper(
                F("product__price") - (F("product__price") * F("product__percentage") / 100),
                output_field=DecimalField()
            )
        ).filter(
            calculated_offer_price__gte=min_price,
            calculated_offer_price__lte=max_price
        )

    # Apply navbar section filter
    if section in SHOP_SECTIONS:
        section_filter = Q()
        for name in SHOP_SECTIONS[section]:
            section_filter |= Q(product__category__name__iexact=name)
        products_color = products_color.filter(section_filter)

    # Apply category filter
    if selected_category_ids:
        products_color = products_color.filter(product__category__id__in=selected_category_ids)

    # Apply brand filter
    if selected_brand_ids:
        products_color = products_color.filter(product__brand__id__in=selected_brand_ids)

    # Apply color filter
    if selected_color_ids:
        color_filter = Q()
        for color in selected_color_ids:
            color_filter |= Q(color__iexact=color)
        products_color = products_color.filter(color_filter)

    # Apply size filter: only products with that size in stock
    if selected_sizes:
        size_filter = Q()
        for size in selected_sizes:
            size_filter |= Q(size__iexact=size)
        in_stock = ProductSize.objects.filter(size_filter, quantity__gt=0, is_deleted=False)
        products_color = products_color.filter(id__in=in_stock.values("productcolor_id"))

    # Apply ordering
    if ordering == "best" and found_ids:
        places = [When(product_id=pk, then=place) for place, pk in enumerate(found_ids)]
        products_color = products_color.order_by(Case(*places, output_field=IntegerField()))
    elif ordering in ("name", "best"):
        products_color = products_color.order_by("product__name")
    elif ordering == "-name":
        products_color = products_color.order_by("-product__name")
    elif ordering == "price":
        products_color = products_color.annotate(
            calculated_offer_price=ExpressionWrapper(
                F("product__price") - (F("product__price") * F("product__percentage") / 100),
                output_field=DecimalField()
            )
        ).order_by("calculated_offer_price")
    elif ordering == "-price":
        products_color = products_color.annotate(
            calculated_offer_price=ExpressionWrapper(
                F("product__price") - (F("product__price") * F("product__percentage") / 100),
                output_field=DecimalField()
            )
        ).order_by("-calculated_offer_price")
    elif ordering == "created_at":
        products_color = products_color.order_by("product__created_at")

    # A fixed order stops products repeating or going missing between pages
    products_color = products_color.order_by(*products_color.query.order_by, "id")

    # Pagination
    page = request.GET.get("page", 1)
    product_Paginator = Paginator(products_color, 12)  # 12 products per page
    
    try:
        products = product_Paginator.page(page)
    except PageNotAnInteger:
        products = product_Paginator.page(1)
    except EmptyPage:
        products = product_Paginator.page(product_Paginator.num_pages)

    filters = filter_choices()

    # Show the navbar section (Women, Men...) in the Category dropdown too
    if section in SHOP_SECTIONS and not selected_category_ids:
        names = {name.lower() for name in SHOP_SECTIONS[section]}
        selected_category_ids = [str(c.id) for c in filters["categories"] if c.name.lower() in names][:1]

    context = {
        "products_color": products,
        "filters": filters,
        "ordering": ordering,
        "selected_size": selected_sizes,
        "page_obj": products,
        "is_paginated": product_Paginator.num_pages > 1,
        "paginator": product_Paginator,
        "search_query": search_query,
        "selected_category": selected_category_ids,
        "selected_brand": selected_brand_ids,
        "selected_color": selected_color_ids,
    }
    
    return render(request, "shop.html", context)

@never_cache  # Decorator to prevent the filtered products page from being cached
def filtered_products_cat(request):
    # Old filter address: the shop page does all the filtering now.
    return redirect(f"{reverse('shop_page')}?{request.GET.urlencode()}")


def product_filter_view(request):
    # The shop page already filters by brand, so send the visitor there.
    brands = [value for value in request.GET.getlist("brand") if value.isdecimal()]
    return redirect(f"{reverse('shop_page')}?{urlencode({'brand': brands}, doseq=True)}")












######################################################################### PROFILE SECTION #######################################################################################

def profile(request):
    if request.user.is_authenticated:
        user = request.user
    cart_count = 0  # Initialize cart count to 0
    if request.user.is_authenticated:  # Check if the user is authenticated
        try:
            user_cart = User_Cart.objects.get(customer__user=request.user)  # Try to get the user's cart
            cart_count = CartItem.objects.filter(user_cart=user_cart).count()  # Count the number of items in the cart
        except User_Cart.DoesNotExist:  # If the cart does not exist, pass
            pass
        customer = Customer.objects.get(user=user.id)
        context = {"user": user, "customer": customer,'cart_count':cart_count}
        return render(request, "personal_info.html", context)

    else:
        return redirect("login")


from .registration import (
    log_in as log_in,
    otp as otp,
    register as register,
    resend_otp as resend_otp,
    validate_register as validate_register,
)
        


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def edit_profile(request, info_id):
    user = request.user
    try:
        customer = Customer.objects.get(id=info_id, user=user)
    except Customer.DoesNotExist:
        messages.error(request, "Customer not found.")
        return redirect("profile")

    if request.method == "POST":
        try:
            first_name = request.POST.get("first_name")
            last_name = request.POST.get("last_name")
            gender = request.POST.get("gender")
            phone_number = request.POST.get("phone_number")

            names = (first_name or "").strip(), (last_name or "").strip()
            if any(not name or len(name) > 150 or re.search(r"[\d<>]", name) for name in names):
                messages.error(request, "Please enter your first and last name, without numbers.")
                return redirect("edit_profile", info_id=customer.id)

            if not re.fullmatch(r"[0-9]{10,12}", phone_number or ""):
                messages.error(request, "Mobile number must be 10 to 12 digits.")
                return redirect("edit_profile", info_id=customer.id)

            # The last 10 digits, so 919876543210 and 9876543210 count as the same number
            if Customer.objects.filter(phone_number__endswith=phone_number[-10:]).exclude(pk=customer.pk).exists():
                messages.error(request, "This mobile number is already used by another account.")
                return redirect("edit_profile", info_id=customer.id)

            # The email stays the same: it was proved with a code when the account was made
            customer.user.first_name, customer.user.last_name = names
            customer.gender = gender
            customer.phone_number = phone_number
            with transaction.atomic():
                customer.user.save()
                customer.save()

            messages.success(request, "Profile updated successfully.")
            return redirect(profile)
        except Exception:
            messages.error(
                request, "An error occurred while updating your profile."
            )
            return redirect("edit_profile", info_id=customer.id)

    context = {"user": user, "customer": customer}
    return render(request, "edit_personalinfo.html", context)
















@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def change_password(request, pass_id):
    if pass_id != request.user.pk:
        raise Http404

    user = request.user
    if request.method == "POST":
        current_password = request.POST.get("current_password")
        new_password = request.POST.get("new_password")
        confirm_password = request.POST.get("confirm_password")

        if not check_password(current_password, user.password):
            messages.error(request, "Current password is incorrect.")
            return redirect("change_password", pass_id=user.id)

        if new_password != confirm_password:
            messages.error(request, "Passwords do not match.")
            return redirect("change_password", pass_id=user.id)
        try:
            validate_password(new_password, user)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("change_password", pass_id=user.id)

        user.set_password(new_password)
        user.save()
        # Keeps this browser logged in; other devices are logged out
        update_session_auth_hash(request, user)
        messages.success(request, "Your password was successfully updated!")
        return redirect("profile")
    context = {"user": user, "customer": Customer.objects.get(user=user)}
    return render(request, "personal_info.html", context)

def address_problem(data):
    """Say what is wrong with a delivery address, or return "" when it is fine."""
    words = r"[^\W\d_]+(?:[ .'-]+[^\W\d_]+)*\.?"
    checks = (
        ("first_name", 200, words, "First name must contain only letters and spaces."),
        ("last_name", 200, words, "Last name must contain only letters and spaces."),
        ("mobile_number", 12, r"[0-9]{10,12}", "Mobile number must be 10 to 12 digits."),
        ("city", 100, words, "City name must contain only letters and spaces."),
        ("state", 100, words, "State name must contain only letters and spaces."),
        ("country", 100, words, "Country name must contain only letters and spaces."),
        ("house_name", 200, r"[\w\s.,/#'-]+", "House name must contain only letters, numbers, spaces, hyphens, or slashes."),
        ("postal_code", 10, r"[0-9]+", "Postal code must contain only digits."),
    )
    for name, longest, allowed, message in checks:
        if len(data[name]) > longest or not re.fullmatch(allowed, data[name]):
            return message
    try:
        validate_email(data["email"])
    except ValidationError:
        return "Please enter a valid email address."
    return ""


def already_saved(user, data):
    """True when this customer already has exactly this address."""
    fields = ("first_name", "last_name", "house_name", "city", "state", "country", "postal_code")
    same = {f"{name}__iexact": data[name] for name in fields}
    return Address.objects.filter(user=user, is_deleted=False, phone_number=data["mobile_number"], **same).exists()


def address(request):
    try:
        if request.user.is_authenticated:
            address_list = Address.objects.filter(user=request.user.pk, is_deleted=False)
            next_page = request.GET.get("next", "")
            context = {"address": address_list, "next_page": next_page}
            return render(request, "address.html", context)
        else:
            return redirect("login")
    except Exception as e:
        messages.error(request, f"An error occurred: {e}")
        return render(request, "address.html")



@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def add_address(request):
    # Check if the user is authenticated
    if request.user.is_authenticated:
        # Handle form submission
        if request.method == "POST":
            user = request.user
            
            # Extract form data from the POST request
            form_data = {
                "first_name": request.POST.get("first_name"),
                "last_name": request.POST.get("last_name"),
                "email": request.POST.get("email"),
                "city": request.POST.get("city"),
                "state": request.POST.get("state"),
                "country": request.POST.get("country"),
                "postal_code": request.POST.get("postal_code"),
                "house_name": request.POST.get("house_name"),
                "mobile_number": request.POST.get("mobile_number"),
            }

            # Check if all fields are filled
            if not all(form_data.values()):
                messages.error(request, "Please fill up all the fields.")
                return redirect("add_address")

            problem = address_problem(form_data)
            if problem:
                messages.error(request, problem)
                return redirect("add_address")
            if already_saved(user, form_data):
                messages.error(request, "You have already saved this address.")
                return redirect("add_address")

            # Create a new Address object and save it to the database
            Address.objects.create(
                user=user,
                first_name=form_data["first_name"],
                last_name=form_data["last_name"],
                email=form_data["email"],
                city=form_data["city"],
                state=form_data["state"],
                country=form_data["country"],
                postal_code=form_data["postal_code"],
                house_name=form_data["house_name"],
                phone_number=form_data["mobile_number"],
            )
            messages.success(request, "User address created successfully.")
            return redirect("checkout" if request.POST.get("next") == "checkout" else "address")
    
    # Render the address form template if not POST request
    return render(request, "add_address.html")


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def edit_address(request, address_id):
    try:
        address = Address.objects.get(id=address_id, user=request.user)
        if request.method == "POST":
            form_data = {
                "first_name": request.POST.get("first_name"),
                "last_name": request.POST.get("last_name"),
                "email": request.POST.get("email"),
                "city": request.POST.get("city"),
                "state": request.POST.get("state"),
                "country": request.POST.get("country"),
                "postal_code": request.POST.get("postal_code"),
                "house_name": request.POST.get("house_name"),
                "mobile_number": request.POST.get("mobile_number"),
            }

            if not all(form_data.values()):
                messages.error(request, "Please fill up all the fields.")
                return redirect("edit_address", address_id=address_id)

            problem = address_problem(form_data)
            if problem:
                messages.error(request, problem)
                return redirect("edit_address", address_id=address_id)

            address.first_name = form_data["first_name"]
            address.last_name = form_data["last_name"]
            address.email = form_data["email"]
            address.city = form_data["city"]
            address.state = form_data["state"]
            address.country = form_data["country"]
            address.postal_code = form_data["postal_code"]
            address.house_name = form_data["house_name"]
            address.phone_number = form_data["mobile_number"]
            address.save()

            messages.success(request, "Address updated successfully.")
            return redirect("address")

        context = {"address": address}
        return render(request, "edit_address.html", context)
    except Address.DoesNotExist:
        messages.error(request, "Address not found.")
        return redirect("address")


@login_required(login_url="login")
@require_POST
def delete_address(request, address_id):
    try:
        address = Address.objects.get(
            id=address_id,
            user=request.user,
            is_deleted=False,
        )
        address.is_deleted = True
        address.save()
        messages.success(request, "Address deleted successfully.")
        return redirect("address")
    except Address.DoesNotExist:
        messages.error(request, "Address not found.")
        return redirect("address")

#!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!END PROFILE SECTION !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!1
def wallet_view(request):
    # Check if the user is authenticated
    if request.user.is_authenticated:
        # Get or create a Wallet object for the current user
        # If the wallet exists, it is retrieved; if not, a new one is created
        wallet, created = Wallet.objects.get_or_create(user=request.user)
        
        # Retrieve all wallet transactions associated with the user's wallet
        # Transactions are ordered by transaction time in descending order
        wallet_transactions = Wallet_transaction.objects.filter(wallet=wallet).order_by(
            "-transaction_time"
        )
        
        # Prepare the context dictionary to pass to the template
        context = {
            "wallet": wallet,                      # The user's wallet object
            "wallet_transactions": wallet_transactions  # The user's wallet transactions
        }
        
        # Render the 'wallet.html' template with the provided context
        return render(request, "wallet.html", context)
    else:
        # If the user is not authenticated, redirect them to the login page
        return redirect("login")

    
def referral(request):
    if request.user.is_authenticated:
        user = request.user
        customer = Customer.objects.get(user=user)
        referral_code = customer.referral_code
        amount = customer.referral_count * 100
        sign_up_url = reverse("register")

        referral_link = request.build_absolute_uri(
            sign_up_url + f"?ref={referral_code}"
        )
        return render(
            request,
            "refferral.html",
            {"customer": customer, "amount": amount, "referral_link": referral_link},
        )
    else:
        return redirect("login")




"""from django.conf import settings
import pdfkit


def invoice(request, product_id):
    if request.user.is_authenticated:
        try:
            # Fetch the current customer and their related order items
            user = get_object_or_404(Customer, user=request.user)
            order_items = get_object_or_404(OrderItem, id=product_id, order__customer=user)

            # Calculate the subtotal of the order
            sub_total = order_items.product.product.offer_price * order_items.qty

            # Initialize discount and shipping fee
            discount_amount = 0
            shipping_fee = 0

            # Fetch the order to check if any coupon was applied
            order = order_items.order
            if order.coupon_name:
                try:
                    coupon = Coupon.objects.get(coupon_name=order.coupon_name, is_active=True)
                    discount_amount = (sub_total * coupon.discount_percentage) / 100
                except Coupon.DoesNotExist:
                    discount_amount = 0

            # Apply shipping fee logic
            cart_qty = order_items.qty
            shipping_fee = 0 if cart_qty > 5 else 99

            # Calculate final total
            total = sub_total - discount_amount + shipping_fee

            # Fetch the address associated with the user
            address = get_object_or_404(Address, user=request.user, is_deleted=False)

            # Define the seller's name
            seller_name = "SARAAM"

            # Create the context for rendering the template
            context = {
                "order_items": order_items,
                "sub_total": sub_total,
                "discount_amount": discount_amount,
                "shipping_fee": shipping_fee,
                "total": total,
                "customer_details": {
                    "first_name": address.first_name,
                    "last_name": address.last_name,
                    "email": address.email,
                    "house_name": address.house_name,
                    "street_name": address.street_name,
                    "city": address.city,
                    "state": address.state,
                    "postal_code": address.postal_code,
                    "country": address.country,
                    "phone_number": address.phone_number,
                },
                "seller_name": seller_name,
            }

            # Render the invoice HTML with the context data
            html_string = render_to_string("invoices.html", context)

            # Determine path to wkhtmltopdf based on environment
            if settings.DEBUG:  # For local development (Windows)
                path_to_wkhtmltopdf = "C:/Program Files/wkhtmltopdf/bin/wkhtmltopdf.exe"
            else:  # For server (Linux)
                path_to_wkhtmltopdf = '/usr/bin/wkhtmltopdf'

            print(f"Using wkhtmltopdf path: {path_to_wkhtmltopdf}")  # Debugging line
            
            # Configure pdfkit with the correct path to wkhtmltopdf
            config = pdfkit.configuration(wkhtmltopdf=path_to_wkhtmltopdf)

            # Generate the PDF from the rendered HTML string
            pdf = pdfkit.from_string(html_string, False, configuration=config)

            # Create the HTTP response to serve the PDF file
            response = HttpResponse(pdf, content_type="application/pdf")
            response["Content-Disposition"] = 'attachment; filename="invoice.pdf"'

            return response

        except (OrderItem.DoesNotExist, Address.DoesNotExist) as e:
            # Log the exception or handle it as needed
            return HttpResponse("Error generating invoice. Please ensure all data is correct.")
    else:
        return redirect("login")"""



import os
import logging
from django.conf import settings
from django.shortcuts import get_object_or_404, render, redirect
from django.template.loader import render_to_string
from django.http import HttpResponse

logger = logging.getLogger(__name__)

def invoice(request, product_id):
    if not request.user.is_authenticated:
        return redirect("login")

    customer = get_object_or_404(Customer, user=request.user)
    order_item = get_object_or_404(
        OrderItem, id=product_id, order__customer=customer
    )
    order = order_item.order
    items = order.order.select_related("product__product").order_by("id")
    address = order.shipping_address_set.first()

    response = HttpResponse(
        build_invoice_pdf(order, items, address), content_type="application/pdf"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="invoice_{order.tracking_id}.pdf"'
    )
    return response
