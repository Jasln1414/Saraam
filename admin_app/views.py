from PIL import Image
from django.http import HttpResponseRedirect
from django.shortcuts import render, redirect, HttpResponse
from django.core.files.uploadedfile import UploadedFile
from django.contrib.auth.models import User
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from django.contrib import messages, auth
from django.contrib.auth import authenticate
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, logout
from django.db.models import Q
from django.shortcuts import get_object_or_404
from .models import *
from django.urls import reverse
from cart_app.models import *
from accounts.login_limit import LOCKED_MESSAGE, is_locked
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode
from xml.sax.saxutils import escape
from django.core.exceptions import ObjectDoesNotExist
from django.http import JsonResponse
from django.db import DatabaseError, IntegrityError, transaction
from django.conf import settings
from django.db.models import Sum, F
from django.utils.crypto import get_random_string
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from io import BytesIO
import re
from collections import Counter
import logging
import xlsxwriter
from django.utils import timezone
from .forms import CategoryOfferForm, CouponForm, ProductCreateForm, ProductEditForm

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.units import inch
from cart_app.forms import RejectReturnForm, reason_text


logger = logging.getLogger(__name__)
from django.db.models import Count
from django.db.models.functions import TruncDate
from datetime import datetime


PRODUCT_PER_PAGE = 9






# Create your views here


@never_cache
def admin_login(request):
    try:
        if request.user.is_superuser:
            return redirect("dashboard")
        if request.method == "POST":
            username = request.POST.get("username")
            password = request.POST.get("password")
            sp_user = authenticate(request, username=username, password=password)
            if sp_user is not None and sp_user.is_superuser:
                login(request, sp_user)
                return redirect("dashboard")
            elif is_locked(request, username):
                messages.error(request, LOCKED_MESSAGE)
            else:
                messages.error(request, "Sorry, only admins are allowed.")
        return render(request, "login.html")
    except Exception as e:
        messages.error(request, str(e))
        return redirect("admin_login")



@login_required
@never_cache
def dashboard(request):
    """Sales, returns, refunds, orders and stock on one page, for one month or for all time."""
    if not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")

    today = timezone.localtime()
    months = []
    year, month = today.year, today.month
    for _ in range(12):
        months.append(datetime(year, month, 1))
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    chosen = request.GET.get("month", "")
    if chosen not in [day.strftime("%Y-%m") for day in months]:
        chosen = ""

    start, end = _report_period({"month": chosen})
    items = OrderItem.objects.all()
    orders = Order.objects.all()
    if chosen:
        items = items.filter(created_at__gte=start, created_at__lt=end)
        orders = orders.filter(created_at__gte=start, created_at__lt=end)

    was_returned = Q(return_product=True) | Q(status="Returned")
    sold = _with_money_paid(items.filter(cancel=False, status__in=["Delivered", "Returned"]))
    returned = [item for item in sold if item.return_product or item.status == "Returned"]
    sold_total = sum(item.paid for item in sold)
    returned_total = sum(item.paid for item in returned)

    # Chart: every day of the chosen month, or the last 12 months
    style = "%Y-%m-%d" if chosen else "%Y-%m"
    if chosen:
        points = [start + timedelta(days=n) for n in range((end - start).days) if start + timedelta(days=n) <= today]
    else:
        points = list(reversed(months))
    sales_by, returns_by = Counter(), Counter()
    for item in sold:
        sales_by[timezone.localtime(item.created_at).strftime(style)] += item.paid
    for item in returned:
        returns_by[timezone.localtime(item.created_at).strftime(style)] += item.paid
    chart = [
        {
            "label": f"{point.day} {point:%b}" if chosen else f"{point:%b %Y}",
            "sold": sales_by[point.strftime(style)],
            "returned": returns_by[point.strftime(style)],
        }
        for point in points
    ]

    def most_sold(name_of, limit):
        counts = Counter()
        for item in sold:
            if item.product:
                counts[name_of(item.product)] += item.qty
        top = counts.most_common(limit)
        return [{"item": name, "count": count, "width": round(100 * count / top[0][1])} for name, count in top if count]

    statuses = dict(items.values_list("status").annotate(Count("id")).order_by())
    returned_count = items.filter(was_returned).count()
    steps = [
        ("Order placed", statuses.get("Order Placed", 0)),
        ("Shipped", statuses.get("Shipped", 0)),
        ("Out for delivery", statuses.get("Out for Delivery", 0)),
        ("Delivered", items.filter(status="Delivered").exclude(was_returned).count()),
        ("Returned", returned_count),
        ("Cancelled", statuses.get("Cancelled", 0)),
    ]
    most = max(count for _, count in steps) or 1
    asked = items.filter(request_return=True)
    context = {
        "months": [{"value": day.strftime("%Y-%m"), "name": f"{day:%B %Y}"} for day in months],
        "chosen": chosen,
        "sold_total": sold_total,
        "returned_total": returned_total,
        "kept_total": sold_total - returned_total,
        "sold_count": sum(item.qty for item in sold),
        "returned_pieces": sum(item.qty for item in returned),
        "order_count": orders.count(),
        "customer_count": Customer.objects.count(),
        "low_stock": ProductSize.objects.filter(
            quantity__lte=3, is_deleted=False, productcolor__is_deleted=False, productcolor__product__is_deleted=False
        ).count(),
        "chart": chart,
        "steps": [{"name": name, "count": count, "width": round(100 * count / most)} for name, count in steps],
        "return_steps": [
            {"name": "Waiting for your answer", "show": "waiting", "count": asked.filter(return_approved_at=None).count()},
            {"name": "Approved, item coming back", "show": "approved", "count": asked.exclude(return_approved_at=None).count()},
            {"name": "Received and refunded", "show": "accepted", "count": returned_count},
            {"name": "Refused", "show": "rejected", "count": items.filter(request_return=False, return_reject_reason__gt="").exclude(was_returned).count()},
        ],
        "top_products": most_sold(lambda product: product, 8),
        "top_categories": most_sold(lambda product: product.product.category.name, 5),
        "top_brands": most_sold(lambda product: product.product.brand.name if product.product.brand else "No brand", 5),
    }
    return render(request, "dashboard.html", context)


@never_cache
@require_POST
def admin_logout(request):
    if not request.user.is_authenticated or not request.user.is_superuser:
        return redirect("admin_login")
    try:
        logout(request)
        return redirect("admin_login")
    except Exception as e:
        messages.error(request, str(e))
        return redirect("admin_login")


@never_cache
def customer(request):
    try:
        if request.user.is_superuser:
            users = User.objects.filter(is_superuser=False).order_by("-id")
            return render(request, "customer.html", {"users": users})
    except Exception as e:
        messages.error(request, str(e))
    return redirect("admin_login")


@never_cache
@require_POST
def block_user(request, user_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")

    try:
        user = User.objects.get(id=user_id)
        if user.pk == request.user.pk:
            messages.error(request, "Administrators cannot block their own account.")
            return redirect("customer")

        user.is_active = False
        user.save()
        messages.success(request, f"User {user.username} has been blocked.")

    except Exception as e:
        messages.error(request, str(e))
    return redirect("customer")


@never_cache
@require_POST
def unblock_user(request, user_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")

    try:
        user = User.objects.get(id=user_id)
        user.is_active = True
        user.save()
        messages.success(request, f"User {user.username} has been unblocked.")
    except Exception as e:
        messages.error(request, str(e))
    return redirect("customer")


@never_cache
@require_POST
def user_search(request):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    try:
        get_search = request.POST.get("search", "").strip()
        return_search = (
            User.objects.filter(is_superuser=False)
            .filter(
                Q(username__icontains=get_search)
                | Q(email__icontains=get_search)
            )
            .values(
                "id",
                "username",
                "email",
                "date_joined",
                "is_active",
            )
            .order_by("-id")
        )
        return render(request, "customer.html", {"users": return_search})
    except Exception as e:
        messages.error(request, str(e))
    return redirect("customer")


@never_cache
def category(request):
    try:
        if request.user.is_superuser:
            cat_gory = Category.objects.filter(is_deleted=False).order_by("id")
            return render(request, "category/category.html", {"cat_gory": cat_gory})
    except Exception as e:
        messages.error(request, str(e))
    return redirect("admin_login")


@never_cache
def add_category(request):
    return _save_category(request)


@never_cache
def edit_category(request, cat_id):
    if not request.user.is_superuser:
        return redirect("admin_login")
    return _save_category(request, get_object_or_404(Category, id=cat_id))


def _name_and_text(request, model, item, name_field):
    """Check a category or brand form. Gives the values and the first problem."""
    name = " ".join(request.POST.get(name_field, "").split())
    description = request.POST.get("description", "").strip()
    same_name = model.objects.filter(name__iexact=name).exclude(pk=item.pk if item else None)
    word = model.__name__
    error = ""
    if not name:
        error = f"{word} name is required."
    elif len(name) > model._meta.get_field("name").max_length:
        error = f"{word} name can have up to {model._meta.get_field('name').max_length} letters."
    elif len(description) < 10:
        error = "Description must be at least 10 characters long."
    elif same_name.exists():
        error = f"{word} with this name already exists."
        if same_name.first().is_deleted:
            error = f"A deleted {word.lower()} already has this name. Please choose another name."
    return name, description, error


def _save_category(request, category=None):
    """Add a category, or change the one given."""
    if not request.user.is_superuser:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")
    context = {"category": category}
    if request.method == "POST":
        name, description, error = _name_and_text(request, Category, category, "name")
        image = request.FILES.get("image")
        if not error and not image and not category:
            error = "Please choose a photo."
        if not error and image:
            problem = photo_problem(image)
            error = f"Category photo: {problem}" if problem else ""
        if not error:
            word = "updated" if category else "added"
            category = category or Category()
            category.name, category.description = name, description
            if image:
                category.cat_image = image
            category.save()
            messages.success(request, f"Category {word} successfully.")
            return redirect("category")
        messages.error(request, error)
        context.update(name=name, description=description, sent=True)
    return render(request, "category/add_category.html", context)


@never_cache
@require_POST
def islisted(request, cat_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    try:
        listed = Category.objects.get(id=cat_id)
        listed.is_listed = True
        listed.save()
        Product.objects.filter(category=listed).update(is_listed=True)

    except Exception as e:
        messages.error(request, str(e))
    return redirect("category")


@never_cache
@require_POST
def isunlisted(request, cat_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    try:
        listed = Category.objects.get(id=cat_id)
        listed.is_listed = False
        listed.save()
        Product.objects.filter(category=listed).update(is_listed=False)

    except Exception as e:
        messages.error(request, str(e))
    return redirect("category")


@never_cache
@require_POST
def is_deleted(request, cat_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    try:
        deleted = Category.objects.get(id=cat_id)
        deleted.is_deleted = True
        deleted.save()
    except Exception as e:
        messages.error(request, str(e))
    return redirect("recyclebin")


# _____________________________________________________________Product_____________________________________________________________________


@never_cache
def product(request):
    try:
        if request.user.is_superuser:
            #next_url = request.GET.get("next", "/")
            products = ProductColorImage.objects.filter(is_deleted=False).order_by("id")
            page = request.GET.get("page", 1)
            product_Paginator = Paginator(products, PRODUCT_PER_PAGE)

            try:
                products = product_Paginator.page(page)
            except PageNotAnInteger:
                products = product_Paginator.page(1)
            except EmptyPage:
                products = product_Paginator.page(product_Paginator.num_pages)

            context = {
                "products": products,
                "page_obj": products,
                "is_paginated": product_Paginator.num_pages > 1,
                "paginator": product_Paginator,
            }
            return render(request, "product/product.html", context)
        else:
            messages.error(request, "Only admins are allowed.")
            return redirect("admin_login")
    except Exception as e:
        messages.error(request, str(e))
        return redirect("admin_login")


PHOTO_ENDINGS = (".jpg", ".jpeg", ".png", ".webp")
PHOTO_MAX_BYTES = 5 * 1024 * 1024
PHOTO_MIN_SIDE = 300
PHOTO_MAX_PIXELS = 50_000_000


def photo_problem(file):
    """Say what is wrong with an uploaded photo, or return "" when it is fine."""
    if not isinstance(file, UploadedFile) or not file.name.lower().endswith(PHOTO_ENDINGS):
        return "please choose a JPG, PNG or WEBP picture."
    if file.size > PHOTO_MAX_BYTES:
        return "the picture must be 5 MB or smaller."
    try:
        file.seek(0)
        picture = Image.open(file, formats=("JPEG", "PNG", "WEBP"))
        width, height = picture.size
        if min(width, height) < PHOTO_MIN_SIDE:
            return f"the picture is too small. It must be at least {PHOTO_MIN_SIDE} x {PHOTO_MIN_SIDE} pixels."
        if width * height > PHOTO_MAX_PIXELS:
            return "the picture has too many pixels. Please choose a smaller one."
        # Opening reads only the start of the file; loading finds damaged pictures
        picture.load()
    except Exception:
        return "this file is damaged or is not a picture."
    finally:
        file.seek(0)
    return ""


@never_cache
@require_http_methods(["GET", "POST"])
def edit_product(request, product_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")

    try:
        product_id = int(product_id)
        if product_id < 1:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        messages.error(request, "Product not found.")
        return redirect("product")

    try:
        color_image = ProductColorImage.objects.get(id=product_id)
        sizes = ProductSize.objects.filter(productcolor_id=color_image.pk)
        # A deleted brand only shows when this product still uses it
        brands = Brand.objects.filter(
            Q(is_deleted=False) | Q(pk=color_image.product.brand_id)
        ).order_by("name")
        available_sizes = [size.size for size in sizes]
        form = ProductEditForm(
            request.POST if request.method == "POST" else None,
            product=color_image.product,
            categories=[color_image.product.category],
            brands=brands,
        )
        edit_context = {
            "color_image": color_image,
            "sizes": sizes,
            "brands": brands,
            "available_sizes": available_sizes,
            "form": form,
        }

        def render_edit_form():
            for size in sizes:
                size.form_quantity = (
                    request.POST.get(size.size, size.quantity)
                    if request.method == "POST"
                    else size.quantity
                )
            return render(request, "product/edit_product.html", edit_context)

        if request.method == "POST":
            if not form.is_valid():
                return render_edit_form()

            data = form.cleaned_data
            exp_date = data["exp_date"]
            today = timezone.now().date()
            if exp_date and (exp_date < today or exp_date == today):
                form.add_error("exp_date", "Expiry date cannot be in the past or today.")
                return render_edit_form()

            size_updates = []
            invalid_quantities = []
            for size in sizes:
                if size.size not in request.POST:
                    continue

                quantity_value = request.POST.get(size.size, "").strip()
                if (
                    not quantity_value
                    or not quantity_value.isascii()
                    or not quantity_value.isdecimal()
                ):
                    invalid_quantities.append(size.size)
                    continue

                try:
                    quantity = int(quantity_value)
                except ValueError:
                    invalid_quantities.append(size.size)
                    continue

                size_updates.append((size, quantity))

            if invalid_quantities:
                for size_name in invalid_quantities:
                    form.add_error(
                        None,
                        f"Quantity for size {size_name} must be a non-negative integer.",
                    )
                return render_edit_form()

            image1 = request.FILES.get("image1")
            image2 = request.FILES.get("image2")
            image3 = request.FILES.get("image3")
            image4 = request.FILES.get("image4")
            for image_name, image in (
                ("Photo 1", image1),
                ("Photo 2", image2),
                ("Photo 3", image3),
                ("Photo 4", image4),
            ):
                problem = photo_problem(image) if image else ""
                if problem:
                    form.add_error(None, f"{image_name}: {problem}")
                    return render_edit_form()

            expiry_at = None
            if exp_date:
                expiry_at = datetime.combine(exp_date, datetime.min.time())
                if settings.USE_TZ:
                    expiry_at = timezone.make_aware(expiry_at)

            product = color_image.product
            image_fields = ("image1", "image2", "image3", "image4")
            original_images = {
                field_name: getattr(color_image, field_name)
                for field_name in image_fields
            }
            original_image_names = {
                field_name: getattr(image, "name", None)
                for field_name, image in original_images.items()
            }
            instance_states = [
                (instance, instance.__dict__.copy())
                for instance in (product, color_image, *sizes)
            ]

            def restore_instances_and_uploaded_files():
                for field_name in image_fields:
                    try:
                        replacement = getattr(color_image, field_name)
                        replacement_name = getattr(replacement, "name", None)
                        if (
                            replacement_name
                            and replacement_name != original_image_names[field_name]
                            and getattr(replacement, "_committed", False)
                        ):
                            replacement.storage.delete(replacement_name)
                    except Exception:
                        logger.exception(
                            "Could not remove an uploaded product image after rollback."
                        )

                for instance, state in instance_states:
                    try:
                        instance.__dict__.clear()
                        instance.__dict__.update(state)
                    except Exception:
                        logger.exception(
                            "Could not restore a product edit instance after rollback."
                        )

            try:
                with transaction.atomic():
                    product.name = data["name"]
                    product.per_expiry_date = expiry_at
                    product.description = data["description"]
                    product.type = data["type"]
                    product.price = data["price"]
                    product.percentage = data["percentage"] or 0
                    product.category_id = data["category"]
                    product.brand_id = data["brand"]
                    product.sku = data["sku"]
                    product.price_usd = data["price_usd"]
                    product.price_inr = data["price_inr"]
                    product.discount_percentage_usd = (
                        data["discount_percentage_usd"] or Decimal("0")
                    )
                    product.discount_percentage_inr = (
                        data["discount_percentage_inr"] or Decimal("0")
                    )
                    product.discount_start_date_usd = data["discount_start_date_usd"]
                    product.discount_end_date_usd = data["discount_end_date_usd"]
                    product.discount_start_date_inr = data["discount_start_date_inr"]
                    product.discount_end_date_inr = data["discount_end_date_inr"]
                    product.save()

                    for field_name, image in zip(
                        image_fields, (image1, image2, image3, image4)
                    ):
                        if image:
                            setattr(color_image, field_name, image)
                    color_image.save()

                    for size, quantity in size_updates:
                        size.quantity = quantity
                        size.save()
            except Exception:
                restore_instances_and_uploaded_files()
                logger.exception("Product edit failed; changes were rolled back.")
                form.add_error(
                    None,
                    "Product changes could not be saved. No changes were applied.",
                )
                return render_edit_form()

            messages.success(request, "Product updated successfully.")
            page = request.GET.get("page", 1)
            return HttpResponseRedirect(reverse("product") + "?page=" + str(page))

        return render_edit_form()

    except (ProductColorImage.DoesNotExist, Product.DoesNotExist):
        messages.error(request, "Product not found.")
        return redirect("product")
    except DatabaseError:
        messages.error(request, "Product could not be loaded. Please try again.")
        return redirect("product")
    except (ValueError, OverflowError):
        messages.error(request, "Product not found.")
        return redirect("product")



@never_cache
def product_search(request):
    try:
        if request.method == "POST":
            search = request.POST.get("search_product")
            products = ProductColorImage.objects.filter(product__name__icontains=search)
            return render(request, "product/product.html", {"products": products})
        print("successfully send")
    except Exception as e:
        messages.error(request, str(e))
    return redirect("product")


@never_cache
def add_product(request):
    try:
        if request.user.is_superuser:
            categories = Category.objects.filter(is_deleted=False).order_by("name")
            brands = Brand.objects.filter(is_deleted=False).order_by("name")
            form = ProductCreateForm(
                request.POST if request.method == "POST" else None,
                categories=categories,
                brands=brands,
            )
            context = {"categories": categories, "brands": brands, "form": form}

            if request.method == "POST":
                if not form.is_valid():
                    return render(request, "product/add_product.html", context)

                data = form.cleaned_data
                if Product.objects.filter(name=data["name"]).exists():
                    form.add_error("name", "Product with this name already exists.")
                    return render(request, "product/add_product.html", context)

                expiry_date = data["exp_date"]
                if expiry_date:
                    expiry_date = datetime.combine(expiry_date, datetime.min.time())
                    if settings.USE_TZ:
                        expiry_date = timezone.make_aware(expiry_date)

                try:
                    new_product = Product.objects.create(
                        name=data["name"],
                        category_id=data["category"],
                        type=data["type"],
                        brand_id=data["brand"] or None,
                        price=data["price"],
                        percentage=data["percentage"] or 0,
                        per_expiry_date=expiry_date,
                        description=data["description"],
                        sku=data["sku"],
                        price_usd=data["price_usd"],
                        price_inr=data["price_inr"],
                        discount_percentage_usd=(
                            data["discount_percentage_usd"] or Decimal("0")
                        ),
                        discount_percentage_inr=(
                            data["discount_percentage_inr"] or Decimal("0")
                        ),
                        discount_start_date_usd=data["discount_start_date_usd"],
                        discount_end_date_usd=data["discount_end_date_usd"],
                        discount_start_date_inr=data["discount_start_date_inr"],
                        discount_end_date_inr=data["discount_end_date_inr"],
                    )
                except IntegrityError:
                    form.add_error(
                        None,
                        "The product could not be saved because one of its values conflicts with a database constraint.",
                    )
                    return render(request, "product/add_product.html", context)

                messages.success(request, "Product added. Now add its photos.")
                return redirect(f"{reverse('product_image')}?product={new_product.pk}")

            return render(request, "product/add_product.html", context)
    except Exception as e:
        messages.error(request, str(e))
    
    return redirect("admin_login")



@never_cache
def product_image(request):
    try:
        if request.user.is_superuser:
            # Newest first, without the products in the recycle bin
            products = Product.objects.filter(
                Q(color_image__isnull=True) | Q(color_image__is_deleted=False), is_deleted=False
            ).distinct().order_by("-id")
            if request.method == "POST":
                product_id = request.POST.get("product")
                color = request.POST.get("color")
                image1 = request.FILES.get("image1")
                image2 = request.FILES.get("image2")
                image3 = request.FILES.get("image3")
                image4 = request.FILES.get("image4")

                if not all([product_id, color, image1, image2, image3, image4]):
                    messages.error(request, "All fields are required.")
                    return redirect("product_image")
                if not color.strip():
                    messages.error(request, "Color cannot be empty.")
                    return redirect("product_image")
                color = " ".join(color.split())
                if not color.replace(" ", "").isalpha():
                    messages.error(request, "Color must contain only letters.")
                    return redirect("product_image")
                for number, image in enumerate((image1, image2, image3, image4), 1):
                    problem = photo_problem(image)
                    if problem:
                        messages.error(request, f"Photo {number}: {problem}")
                        # Keep the product and colour that were already filled in
                        return redirect(
                            f"{reverse('product_image')}?{urlencode({'product': product_id, 'color': color})}"
                        )

                product = get_object_or_404(Product, id=product_id)
                if not all([product_id, color]):
                    messages.error(request, "Product and color are required.")
                    return redirect("product_image")
                if ProductColorImage.objects.filter(product=product, color__iexact=color, is_deleted=False).exists():
                    messages.error(request, f"{product.name} already has the colour {color}.")
                    return redirect(f"{reverse('product_image')}?product={product.pk}")
                create_product = ProductColorImage.objects.create(
                    product=product,
                    color=color,
                    image1=image1,
                    image2=image2,
                    image3=image3,
                    image4=image4,
                )
                create_product.save()
                messages.success(request, "Photos added. Now add the sizes.")
                return redirect(f"{reverse('product_size')}?color={create_product.pk}")
            else:
                return render(
                    request, "product/product_image.html", {"products": products}
                )
        else:
            return redirect("product")
    except Exception as e:
        messages.error(request, str(e))
        return redirect("product")




def product_size(request):
    try:
        if request.user.is_superuser:
            product_colors = ProductColorImage.objects.filter(
                is_deleted=False, product__is_deleted=False
            ).select_related("product").order_by("-id")
            
            if request.method == "POST":
                product_color_id = request.POST.get("product_color")
                size = request.POST.get("size")
                quantity = request.POST.get("quantity")

                print(f"Product Color ID: {product_color_id}, Size: {size}, Quantity: {quantity}")
                
                # Fetch the ProductColorImage object or return a 404 error if not found
                product_color = get_object_or_404(ProductColorImage, id=product_color_id)

                # Ensure all fields are provided
                if not all([product_color_id, size, quantity]):
                    messages.error(request, "All fields are required.")
                    return redirect("product_size")

                # Validate quantity
                try:
                    quantity = int(quantity)
                    if quantity < 1:
                        raise ValueError
                except ValueError:
                    messages.error(request, "Quantity must be a positive integer.")
                    return redirect("product_size")

                # Validate size
                # Clothes (M), babies (6-12M), watches (42 mm), chains (18 inch)
                size = " ".join(size.split())
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ./-]{0,9}", size):
                    messages.error(request, "Size must be 1 to 10 letters or numbers, such as M, 6-12M, 42 mm or 18 inch.")
                    return redirect("product_size")

                if not size.strip():
                    messages.error(request, "Size cannot be empty.")
                    return redirect("product_size")

                # "m" and "M" are the same size
                if ProductSize.objects.filter(productcolor=product_color, size__iexact=size).exists():
                    messages.error(request, "This size already exists for the selected product color.")
                    return redirect(f"{reverse('product_size')}?color={product_color.pk}")

                # Create a new ProductSize object
                new_product_size = ProductSize.objects.create(
                    productcolor=product_color,
                    size=size,
                    quantity=quantity,
                )
                print(f"New Product Size Created: {new_product_size}")

                messages.success(request, f"Size {size} added. Add another size, or press Finished.")
                return redirect(f"{reverse('product_size')}?color={product_color.pk}")
            
            else:
                # Render the product size form if the request is GET
                chosen = request.GET.get("color", "")
                return render(request, "product/product_size.html", {
                    "product_colors": product_colors,
                    "added_sizes": ProductSize.objects.filter(productcolor_id=chosen, is_deleted=False).order_by("id") if chosen.isdecimal() else [],
                    "size_ideas": ["S", "M", "L", "XL", "XXL", "6-12M", "12-18M", "18-24M", "38 mm", "40 mm", "42 mm", "44 mm", "16 inch", "18 inch", "20 inch", "22 inch", "Free Size"],
                })

        else:
            return redirect("product")

    except Exception as e:
        messages.error(request, str(e))
        return redirect("product")


@never_cache
def view_brand(request):
    if request.user.is_superuser:
        brands = Brand.objects.filter(is_deleted=False, is_listed=True)
        return render(request, "view_brand.html", {"brands": brands})
    else:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")


def add_brand(request):
    return _save_brand(request)


@never_cache
def edit_brand(request, brand_id):
    if not request.user.is_superuser:
        return redirect("admin_login")
    return _save_brand(request, get_object_or_404(Brand, id=brand_id))


def _save_brand(request, brand=None):
    """Add a brand, or change the one given."""
    if not request.user.is_superuser:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")
    context = {"brand": brand}
    if request.method == "POST":
        name, description, error = _name_and_text(request, Brand, brand, "brand_name")
        if not error:
            word = "updated" if brand else "added"
            brand = brand or Brand()
            brand.name, brand.description = name, description
            brand.save()
            messages.success(request, f"Brand {word} successfully.")
            return redirect("view_brand")
        messages.error(request, error)
        context.update(name=name, description=description, sent=True)
    return render(request, "add_brand.html", context)


@never_cache
@require_POST
def delete_brand(request, brand_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")
    brand = get_object_or_404(Brand, id=brand_id)
    brand.is_deleted = True
    brand.save()
    messages.success(request, "Brand deleted successfully.")
    return redirect("view_brand")


# ____________________________________________________________________________________________________________________________________________________

@never_cache
@require_POST
def product_is_deleted(request, product_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    try:
        products = ProductColorImage.objects.get(id=product_id)
        products.is_deleted = True
        products.save()
        page = request.GET.get("page", 1)
        return HttpResponseRedirect(reverse("product") + "?page=" + str(page))
    except Exception as e:
        messages.error(request, str(e))
        return redirect("product")




# ____________________________________________________________________________________________________________________________________________________
@never_cache
@require_POST
def product_is_listed(request, product_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    product_color = get_object_or_404(ProductColorImage, id=product_id)
    product_color.is_listed = True
    product_color.save()
    page = request.GET.get("page", 1)
    return HttpResponseRedirect(reverse("product") + "?page=" + str(page))


@never_cache
@require_POST
def product_is_unlisted(request, product_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    product_color = get_object_or_404(ProductColorImage, id=product_id)
    product_color.is_listed = False
    product_color.save()
    page = request.GET.get("page", 1)
    return HttpResponseRedirect(reverse("product") + "?page=" + str(page))


# ____________________________________________________________________________________________________________________________________________________





def order(request):
    # Retrieve query parameters from the GET request
    from_date = request.GET.get("from")
    to_date = request.GET.get("to")
    search = request.GET.get("search")
    sort_by = request.GET.get("sort_by")

    print(f"{from_date} and {to_date}")

    # Check if the user is a superuser
    if request.user.is_superuser:
        # Set default sorting order if sort_by is not provided
        if not sort_by:
            sort_by = "-created_at"
        
        # Process from_date if provided
        if from_date:
            # Convert from_date from string to a datetime object
            from_date = datetime.strptime(from_date, "%Y-%m-%d")
            # Make the datetime object timezone-aware, set to start of the day
            from_date = timezone.make_aware(
                from_date.replace(hour=0, minute=0, second=0, microsecond=0)
            )
        
        # Process to_date if provided
        if to_date:
            # Convert to_date from string to a datetime object
            to_date = datetime.strptime(to_date, "%Y-%m-%d")
            # Make the datetime object timezone-aware, set to end of the day
            to_date = timezone.make_aware(
                to_date.replace(hour=23, minute=59, second=59, microsecond=999999)
            )

        # Fetch all orders and apply sorting based on the sort_by parameter
        order_details = Order.objects.all().order_by(sort_by)

        # Filter orders based on date range if both from_date and to_date are provided
        if from_date and to_date:
            order_details = Order.objects.filter(
                created_at__range=[from_date, to_date]
            ).order_by(sort_by)
        # Filter orders based on from_date if only from_date is provided
        elif from_date:
            order_details = Order.objects.filter(created_at__gte=from_date).order_by(
                sort_by
            )
        # Filter orders based on to_date if only to_date is provided
        elif to_date:
            order_details = Order.objects.filter(created_at__lte=to_date).order_by(
                sort_by
            )
        # Filter orders based on search term if search is provided
        elif search:
            order_details = Order.objects.filter(
                Q(tracking_id__icontains=search) | Q(payment_method__icontains=search)
            ).order_by(sort_by)

        # Prepare context for rendering the order list page
        context = {
            "order_details": order_details,
        }
        # Render the order list page with the context
        return render(request, "order/order.html", context)
    else:
        # If the user is not a superuser, print a message and redirect to admin login
        print("Redirecting to admin login")
        return redirect("admin_login")
    
def admin_order(request, order_id):
    # Check if the user is a superuser
    if request.user.is_superuser:
        # Retrieve the Order object based on the provided order_id
        order = get_object_or_404(Order, id=order_id)
        # Fetch all OrderItem objects related to the retrieved order
        item = OrderItem.objects.filter(order=order).order_by("id")
        # Print the order items for debugging purposes
        print(item)
        # Get the status choices for OrderItem as a dictionary
        status_choices = dict(OrderItem.STATUS_CHOICES)
        # Retrieve the ShippingAddress object related to the order
        order_address = Shipping_address.objects.filter(order=order).first()

        # Prepare context for rendering the order detail page
        context = {
            "item": item,
            "order": order,
            "status_choices": status_choices,
            "address": order_address,
            "reject_reasons": RejectReturnForm.REASONS,
        }
        # Render the order detail page with the context
        return render(request, "order/order_detail.html", context)
    else:
        # If the user is not a superuser, redirect to admin login
        return redirect("admin_login")


def update_status(request):
    # Check if the user is a superuser and the request method is POST
    if request.user.is_superuser and request.method == "POST":
        # Retrieve order_item_id and new_status from POST data
        order_item_id = request.POST.get("order_item_id")
        new_status = request.POST.get("new_status")
        try:
            # Fetch the OrderItem object based on the provided order_item_id
            order_item = OrderItem.objects.get(id=order_item_id)
            # Save the previous status before updating
            previous_status = order_item.status
            if new_status not in dict(OrderItem.STATUS_CHOICES):
                return JsonResponse({"status": "error", "message": "Please choose a valid status."})
            if previous_status in ("Cancelled", "Returned"):
                return JsonResponse({"status": "error", "message": f"This item is already {previous_status.lower()}."})
            # Update the status of the OrderItem
            order_item.status = new_status
            if new_status == "Delivered" and previous_status != "Delivered":
                order_item.delivered_at = timezone.now()
            order_item.save()

            # If the new status is "Cancelled", update the product size quantity
            if new_status == "Cancelled":
                # Check if the status has actually changed
                if previous_status != new_status:
                    # Fetch the ProductSize object related to the order item
                    product_size = ProductSize.objects.get(
                        productcolor=order_item.product, size=order_item.size
                    )
                    # Increase the quantity by the order item quantity
                    product_size.quantity = F("quantity") + order_item.qty
                    product_size.save()

            # Return a JSON response indicating success
            return JsonResponse({"status": "success"})
        except ObjectDoesNotExist:
            # Return an error response if the order item is not found
            return JsonResponse({"status": "error", "message": "Order item not found."})
        except ProductSize.DoesNotExist:
            # Return an error response if the product size is not found
            return JsonResponse(
                {"status": "error", "message": "Product size not found."}
            )

    # Return an error response if the request is not authorized or invalid
    return JsonResponse(
        {"status": "error", "message": "Unauthorized or invalid request."}
    )

def category_offer(request):
    if not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    if request.user.is_superuser:
        category_off = CategoryOffer.objects.filter(
            category__is_listed=True, category__is_deleted=False
        )
        return render(
            request, "category/cat_offer.html", {"category_off": category_off}
        )




def add_category_offer(request):
    if not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    # Check if the user is a superuser (admin)
    if request.user.is_superuser:
        # Initialize the form for adding a category offer
        form = CategoryOfferForm()

        # Check if the request is a POST request (i.e., form submission)
        if request.method == "POST":
            # Populate the form with the submitted data
            form = CategoryOfferForm(request.POST)
            if form.is_valid():
                # Extract form data
                category = form.cleaned_data.get("category")
                name = form.cleaned_data.get("offer_name")
                
                # Check if the offer name is not just whitespace
                if not name.strip():
                    messages.error(request, "Offer name cannot be empty.")
                    return redirect("add_category_offer")
                
                # Extract other form data
                discount_percentage = form.cleaned_data.get("discount_percentage")
                is_active = form.cleaned_data.get("is_active")
                end_date = form.cleaned_data.get("end_date")
                
                # Print the data for debugging purposes
                print(category, name, discount_percentage, is_active, end_date)
                
                # Get the current date
                today = timezone.now().date()
                
                # Check if all fields are filled
                if not all([category, name, discount_percentage, is_active, end_date]):
                    messages.error(request, "All fields are required.")
                
                # Validate the discount percentage
                elif discount_percentage < 5 or discount_percentage > 90:
                    messages.error(
                        request, "Discount percentage must be between 5 and 90."
                    )
                
                # Check if the selected category exists
                elif not Category.objects.filter(name=category).exists():
                    messages.error(request, "Category does not exist.")
                
                # Ensure the end date is in the future
                elif str(end_date) < str(today):
                    messages.error(
                        request, "End date must be greater than today's date."
                    )
                
                # Ensure the end date is not today's date
                elif str(end_date) and str(end_date) == str(today):
                    messages.error(
                        request, "End date must be greater than today's date."
                    )
                
                # Check if a category offer already exists for the selected category
                elif CategoryOffer.objects.filter(category__name=category).exists():
                    messages.error(
                        request, "Category offer already exists for this category."
                    )
                
                # If all validations pass, create the new category offer
                else:
                    CategoryOffer.objects.create(
                        category=category,
                        offer_name=name,
                        discount_percentage=discount_percentage,
                        is_active=is_active,
                        end_date=end_date,
                    )
                    messages.success(request, "Category offer added successfully.")
                    return redirect("category_offer")

        # Render the form for adding a category offer
        return render(request, "category/add_cat_offer.html", {"form": form})

#xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx CANCEL RETURN XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX




@transaction.atomic
@require_POST
def cancel_order(request, order_id):
    """Cancel one item before it is shipped. A paid item is refunded to the wallet, once."""
    if not (request.user.is_authenticated and request.user.is_superuser):
        return redirect("admin_login")

    # Locked, so pressing the button twice cannot refund twice
    item = OrderItem.objects.select_for_update().filter(id=order_id).first()
    if not item:
        messages.info(request, "Order item does not exist.")
        return redirect("order")
    order = item.order

    if item.status == "Cancelled":
        messages.info(request, "This item has already been cancelled.")
        return redirect("admin_order", order.id)
    # A paid order waits as Pending when the last piece was sold during the payment
    paid = order.payment_method != "COD" and order.paid
    if item.status not in ("Order Placed", "Processing") and not (paid and item.status == "Pending"):
        messages.error(request, "Only an item that has not been shipped can be cancelled.")
        return redirect("admin_order", order.id)
    if not paid and order.payment_method != "COD":
        messages.info(request, "This order has not been paid, so there is nothing to cancel.")
        return redirect("admin_order", order.id)

    took_stock = item.status != "Pending"
    item.request_cancel = True
    item.status = "Cancelled"
    item.save()
    if took_stock:
        ProductSize.objects.filter(productcolor=item.product, size=item.size).update(quantity=F("quantity") + item.qty)

    if not paid:
        messages.success(request, "COD order has been successfully cancelled.")
        return redirect("admin_order", order.id)

    total_quantity = OrderItem.objects.filter(order=order).aggregate(total_quantity=Sum("qty"))["total_quantity"]
    discount_per_item = float(order.discounted_price or 0) / float(total_quantity)
    # The price the customer paid, not today's price
    amount = round((item.each_price - discount_per_item) * item.qty)
    user = order.customer.user
    wallet, _ = Wallet.objects.get_or_create(user=user)
    Wallet.objects.filter(pk=wallet.pk).update(balance=F("balance") + amount)

    transaction_id = "CANCEL_" + get_random_string(3, "ABCDEFGHIJKLMOZ0123456789")
    while Wallet_transaction.objects.filter(transaction_id=transaction_id).exists():
        transaction_id += get_random_string(3, "ABCDEFGHIJKLMOZ0123456789")
    Wallet_transaction.objects.create(
        wallet=wallet, order_item=item, money_deposit=abs(amount), transaction_id=transaction_id
    )
    messages.success(request, f"Amount of ₹{amount} added to {user.username}'s Wallet.")
    return redirect("admin_order", order.id)


@never_cache
def returns(request):
    """Every return: requests waiting for an answer first, then the finished ones."""
    if not request.user.is_superuser:
        return redirect("admin_login")
    kinds = {
        "waiting": Q(request_return=True, return_approved_at=None),
        "approved": Q(request_return=True, return_approved_at__isnull=False),
        "accepted": Q(return_product=True) | Q(status="Returned"),
        "rejected": Q(request_return=False, return_product=False, return_reject_reason__gt="") & ~Q(status="Returned"),
    }
    show = request.GET.get("show")
    wanted = kinds.get(show) or (kinds["waiting"] | kinds["approved"] | kinds["accepted"] | kinds["rejected"])
    items = (
        OrderItem.objects.filter(wanted)
        .select_related("order__customer__user", "product__product__category", "product__product__brand")
        .prefetch_related("order__shipping_address_set")
        .order_by("-request_return", "-id")
    )
    tabs = [("", "All", None)] + [
        (key, label, OrderItem.objects.filter(kinds[key]).count())
        for key, label in (
            ("waiting", "New requests"), ("approved", "Waiting for item"),
            ("accepted", "Refunded"), ("rejected", "Not accepted"),
        )
    ]
    context = {
        "items": items,
        "tabs": tabs,
        "show": show if show in kinds else "",
        "reject_reasons": RejectReturnForm.REASONS,
    }
    return render(request, "order/returns.html", context)


@transaction.atomic
@require_POST
def approve_return(request, return_id):
    """Step 1: the customer may send the item back. No money moves yet."""
    if not (request.user.is_authenticated and request.user.is_superuser):
        return redirect("admin_login")
    item = get_object_or_404(OrderItem.objects.select_for_update(), id=return_id)
    if item.return_state != "waiting" or item.status != "Delivered":
        messages.info(request, "This return has already been answered.")
    else:
        item.return_approved_at = timezone.now()
        item.save()
        messages.success(request, "Return approved. Pay the refund after you receive and check the item.")
    return redirect("admin_order", order_id=item.order_id)


@transaction.atomic
@require_POST
def reject_return(request, return_id):
    if not (request.user.is_authenticated and request.user.is_superuser):
        return redirect("admin_login")
    item = get_object_or_404(OrderItem.objects.select_for_update(), id=return_id)
    form = RejectReturnForm(request.POST)
    if not item.request_return or item.status != "Delivered":
        messages.info(request, "This return has already been answered.")
    elif not form.is_valid():
        messages.error(request, " ".join(error for errors in form.errors.values() for error in errors))
    else:
        item.request_return = False
        item.return_reject_reason = reason_text(form.cleaned_data)
        item.save()
        messages.success(request, "Return not accepted. The customer can see your reason.")
    return redirect("admin_order", order_id=item.order_id)


@transaction.atomic
@require_POST
def return_order(request, return_id):
    if request.user.is_authenticated and request.user.is_superuser:
        try:
            print("Starting return_order function",return_id)
            # Locked, so pressing the button twice cannot refund twice
            return_order = OrderItem.objects.select_for_update().get(id=return_id)
            ord_id = return_order.order.id
            print("Return order details:", return_order)
            print("Status:", return_order.status)
            print("Request return:", return_order.request_return)

            # Ensure the item hasn't already been returned and is eligible for return
            if return_order.status == "Returned":
                messages.info(request, f"Item '{return_order.product.product.name}' has already been returned.")
                return redirect("admin_order", order_id=ord_id)

            condition = request.POST.get("condition")
            if return_order.return_state == "approved" and condition not in dict(OrderItem.CONDITION_CHOICES):
                messages.error(request, "Please choose the condition of the item.")
                return redirect("admin_order", order_id=ord_id)

            # Step 2: the item is back and checked, so the refund can be paid
            if return_order.return_state == "approved" and return_order.status == "Delivered":
                total_discount = return_order.order.discounted_price
                total_quantity = OrderItem.objects.filter(order=return_order.order).aggregate(
                    total_quantity=Sum("qty")
                )["total_quantity"]
                print("Total quantity:", total_quantity)
                
                # Calculate discount per item
                if total_quantity > 0:
                    discount_per_item = float(total_discount) / float(total_quantity)
                else:
                    discount_per_item = 0
                
                # The price the customer paid, not today's price
                refund_amount = round((return_order.each_price - discount_per_item) * return_order.qty)
                print("Refund amount:", refund_amount)

                user = return_order.order.customer.user
                wallet, created = Wallet.objects.get_or_create(user=user)
                wallet.balance += refund_amount
                wallet.save()

                tranc_id = "REFUND_" + get_random_string(6, "ABCLMOZ456789")
                while Wallet_transaction.objects.filter(transaction_id=tranc_id).exists():
                    tranc_id = "REFUND_" + get_random_string(6, "ABCLMOZ456789")

                print("Transaction ID:", tranc_id)

                Wallet_transaction.objects.create(
                    wallet=wallet,
                    order_item=return_order,
                    money_deposit=abs(refund_amount),
                    transaction_id=tranc_id,
                )

                # Mark the item as returned and update the status
                return_order.return_product = True
                return_order.status = "Returned"
                return_order.request_return = False
                return_order.return_condition = condition
                return_order.return_received_at = timezone.now()
                return_order.save()

                # Only a good item goes back on sale
                if condition == "good":
                    ProductSize.objects.filter(
                        productcolor=return_order.product, size=return_order.size
                    ).update(quantity=F("quantity") + return_order.qty)

                messages.success(
                    request,
                    f"Amount of ₹{refund_amount} added to {return_order.order.customer.user.username}'s Wallet for '{return_order.product.product.name}'.",
                )
                print("Order returned successfully for item:", return_order.product.product.name)

            else:
                messages.info(request, "Approve the return first, then pay the refund when the item arrives.")

            return redirect("admin_order", order_id=ord_id)
        
        except OrderItem.DoesNotExist:
            print("Order item does not exist.")
            messages.error(request, "Order item does not exist.")
            return redirect("order")
    else:
        print("User is not superuser")
        return redirect("admin_login")





#!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!COUPON!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!



def admin_coupon(request):
    if request.user.is_superuser:
        coupons = Coupon.objects.filter(is_active=True).order_by("id")
        context = {"coupons": coupons}
        return render(request, "coupon/admin_coupon.html", context)
    else:
        return redirect("admin_login")


@never_cache
def add_coupon(request):
    return _save_coupon(request)


def edit_coupon(request, coupon_id):
    if not request.user.is_superuser:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")
    return _save_coupon(request, get_object_or_404(Coupon, id=coupon_id))


def _save_coupon(request, coupon=None):
    """Add a coupon, or change the one given."""
    if not request.user.is_superuser:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")
    form = CouponForm(request.POST or None, coupon=coupon)
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            word = "edited" if coupon else "added"
            coupon = coupon or Coupon()
            coupon.coupon_code = data["coupon_code"]
            coupon.coupon_name = data["name"]
            coupon.discount_percentage = data["discount_percentage"]
            coupon.minimum_amount = data["minimum_amount"]
            coupon.maximum_amount = data["maximum_amount"]
            # The coupon works until the end of its last day
            ends = datetime.combine(data["end_date"], datetime.max.time()).replace(microsecond=0)
            coupon.expiry_date = timezone.make_aware(ends) if settings.USE_TZ else ends
            coupon.usage_limit = data["usage_limit"]
            coupon.save()
            messages.success(request, f"Coupon {word} successfully.")
            return redirect("admin_coupon")
        messages.error(request, " ".join(e for errors in form.errors.values() for e in errors))
    return render(request, "coupon/add_coupon.html", {"form": form, "coupon": coupon})


@never_cache
@require_POST
def del_coupon(request, coupon_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")
    coupon = get_object_or_404(Coupon, id=coupon_id)
    coupon.delete()
    messages.success(request, "The coupon has been deleted Successfully.")
    return redirect("admin_coupon")
#!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!! SALES REPORT !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!





def _report_period(filters):
    """Turn the chosen dates into a start and an end (the end itself is not included)."""
    def day(text, style="%Y-%m-%d"):
        return timezone.make_aware(datetime.strptime(text, style))

    start = end = None
    if filters.get("from_date"):
        start = day(filters["from_date"])
    if filters.get("to_date"):
        end = day(filters["to_date"]) + timedelta(days=1)  # keep the whole last day
    if filters.get("month"):
        start = day(filters["month"], "%Y-%m")
        end = day((start + timedelta(days=32)).strftime("%Y-%m"), "%Y-%m")
    elif filters.get("year"):
        start = day(f"{int(filters['year']):04d}", "%Y")
        end = day(f"{int(filters['year']) + 1:04d}", "%Y")
    return start, end


def _with_money_paid(sales):
    """The items as a list, each with the money the customer paid for it."""
    sales = list(
        sales.select_related("order__customer__user", "product__product__category", "product__product__brand").order_by("-created_at")
    )
    # The coupon is shared between all pieces in an order, the same way refunds are worked out
    pieces = dict(
        OrderItem.objects.filter(order__in={sale.order_id for sale in sales})
        .values_list("order")
        .annotate(Sum("qty"))
        .order_by()
    )
    for sale in sales:
        price = sale.each_price or 0
        share = float(sale.order.discounted_price or 0) / (pieces[sale.order_id] or 1)
        sale.paid = round((price - share) * sale.qty)
        sale.coupon_share = price * sale.qty - sale.paid
        sale.product_name = sale.product.product.name if sale.product else "Deleted product"
    return sales


def _sales_report_data(filters):
    """Delivered items that were not returned, with the money the customer paid for each."""
    start, end = _report_period(filters)
    sales = OrderItem.objects.filter(cancel=False, return_product=False, status="Delivered")
    if start:
        sales = sales.filter(created_at__gte=start)
    if end:
        sales = sales.filter(created_at__lt=end)
    sales = _with_money_paid(sales)
    totals = {
        "count": len(sales),
        "total": sum(sale.paid for sale in sales),
        "total_discount": sum(sale.coupon_share for sale in sales),
    }
    return sales, totals


def sales_report(request):
    if not request.user.is_superuser or request.method != "GET":
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")

    chosen = {
        "from_date": request.GET.get("from"),
        "to_date": request.GET.get("to"),
        "month": request.GET.get("month"),
        "year": request.GET.get("year"),
    }
    filters = {name: value for name, value in chosen.items() if value}
    try:
        sales, totals = _sales_report_data(filters)
    except (ValueError, OverflowError):
        messages.error(request, "Please choose a valid date.")
        return redirect("sales_report")

    # The download uses the same dates as the page
    request.session["filters"] = filters
    return render(request, "sales_report.html", {"order": sales, **totals})


def download_sales_report(request):
    if not request.user.is_superuser or request.method != "GET":
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")

    file_format = request.GET.get("format")
    if file_format not in ("pdf", "excel"):
        messages.error(request, "Invalid report format.")
        return redirect("sales_report")
    try:
        sales, totals = _sales_report_data(request.session.get("filters", {}))
    except (ValueError, OverflowError):
        messages.error(request, "Please choose the dates again.")
        return redirect("sales_report")

    now = timezone.localtime()
    file_name = f"Sales_Report_{now:%Y-%m-%d_%H-%M}"
    headings = ["Order ID", "Product", "Quantity", "Price each", "Coupon", "Total paid", "Order date"]
    rows = [
        [
            sale.order.tracking_id or "",
            sale.product_name,
            sale.qty,
            sale.each_price or 0,
            sale.coupon_share,
            sale.paid,
            timezone.localtime(sale.created_at).strftime("%d %b %Y"),
        ]
        for sale in sales
    ]
    summary = [
        ("Overall sales count", totals["count"]),
        ("Overall sales revenue (Rs.)", totals["total"]),
        ("Overall coupon discount (Rs.)", totals["total_discount"]),
    ]
    note = "Prices are what customers paid. Delivery charges and returned items are not included."

    if file_format == "pdf":
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=letter)
        styles = getSampleStyleSheet()
        normal = styles["Normal"]
        centered = ParagraphStyle(name="Centered", parent=styles["Heading1"], alignment=1)
        table = Table(
            [headings] + [[row[0], Paragraph(escape(row[1]), normal), *row[2:]] for row in rows],
            colWidths=[82, 130, 50, 58, 48, 58, 68],
            repeatRows=1,
        )
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("TOPPADDING", (0, 0), (-1, 0), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
                    ("BACKGROUND", (0, 1), (-1, -1), colors.whitesmoke),
                    ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ]
            )
        )
        story = [
            Paragraph(f"<b>Sara</b><br/>Email: shop@example.com<br/>Date: {now:%Y-%m-%d}", normal),
            Paragraph("SALES REPORT", centered),
            Spacer(1, 0.2 * inch),
            table,
            Spacer(1, 0.3 * inch),
        ]
        story += [Paragraph(f"<b>{label}:</b> {value}", normal) for label, value in summary]
        story += [Spacer(1, 0.1 * inch), Paragraph(note, normal)]
        doc.build(story)
        response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{file_name}.pdf"'
        return response

    output = BytesIO()
    # Names are saved as plain text, never as Excel formulas
    workbook = xlsxwriter.Workbook(output, {"in_memory": True, "strings_to_formulas": False})
    worksheet = workbook.add_worksheet("Sales Report")
    bold = workbook.add_format({"bold": True})
    worksheet.write_row(0, 0, headings, bold)
    for number, row in enumerate(rows, start=1):
        worksheet.write_row(number, 0, row)
    line = len(rows) + 2
    for label, value in summary:
        worksheet.write(line, 0, label, bold)
        worksheet.write(line, 1, value)
        line += 1
    worksheet.write(line, 0, note)
    worksheet.set_column(0, 1, 30)
    worksheet.set_column(2, 6, 13)
    workbook.close()
    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{file_name}.xlsx"'
    return response


#!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!! PRODUCT RESTORE SECTION !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!

#recycle_bin focuses on displaying and managing the list of deleted items.
#restore focuses on performing the action of restoring an individual item from the list.
@never_cache
def recycle_bin(request):
    try:
        if request.user.is_superuser:
            category = Category.objects.filter(is_deleted=True).order_by("id")

            return render(request, "restore.html", {"category": category})
    except Exception as e:
        messages.error(request, str(e))
    return redirect("admin_login")


@never_cache
@require_POST
def restore(request, cat_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    try:
        restore = Category.objects.get(id=cat_id)
        restore.is_deleted = False
        restore.save()
    except Exception as e:
        messages.error(request, str(e))
    return redirect("category")


@never_cache
@require_POST
def product_restore(request, product_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Only admins are allowed.")
        return redirect("admin_login")
    try:
        restore_product = ProductColorImage.objects.get(id=product_id)
        restore_product.is_deleted = False
        restore_product.save()
        return redirect("product")

    except Exception as e:
        messages.error(request, str(e))
        return redirect("product")

@never_cache
def product_recycle_bin(request):
    try:
        if request.user.is_superuser:
            products = ProductColorImage.objects.filter(is_deleted=True).order_by("id")

            return render(request, "product_restore.html", {"products": products})
    except Exception as e:
        messages.error(request, str(e))
    return redirect("admin_login")





























"""def sales_report(request):
    # Check if the current user is a superuser
    if request.user.is_superuser:
        # Check if the request method is GET
        if request.method == "GET":
            # Retrieve filter values from the GET parameters
            from_date = request.GET.get("from")
            to_date = request.GET.get("to")
            month = request.GET.get("month")
            year = request.GET.get("year")

            # Initialize the base QuerySet to filter OrderItems that are not canceled,
            # not returned, and have a status of 'Delivered', ordered by creation date
            order = OrderItem.objects.filter(
                cancel=False,
                return_product=False,
                status="Delivered",
            ).order_by("created_at")

            # Initialize an empty dictionary to store filters
            filters = {}

            # Apply the 'from_date' filter if provided
            if from_date:
                filters["from_date"] = from_date
                order = order.filter(created_at__gte=from_date)

            # Apply the 'to_date' filter if provided
            if to_date:
                filters["to_date"] = to_date
                order = order.filter(created_at__lte=to_date)

            # Apply the 'month' filter if provided
            if month:
                filters["month"] = month
                year, month = map(int, month.split("-"))
                order = order.filter(created_at__year=year, created_at__month=month)

            # Apply the 'year' filter if provided
            if year:
                filters["year"] = year
                order = order.filter(created_at__year=year)

            # Store the applied filters in the session
            request.session["filters"] = filters

            # Count the number of filtered order items
            count = order.count()

            # Aggregate the total order amount from the filtered results
            total = order.aggregate(total=Sum("order__total"))["total"]

            # Aggregate the total discount from the filtered results
            total_discount = order.aggregate(
                total_discount=Sum("order__discounted_price")
            )["total_discount"]

            # Prepare the context data for rendering the template
            context = {
                "order": order,
                "count": count,
                "total": total,
                "total_discount": total_discount,
            }

            # Store overall sales data in the session for later use
            request.session["overall_sales_count"] = count
            request.session["overall_order_amount"] = total
            request.session["overall_discount"] = total_discount

            # Render the sales report template with the context data
            return render(request, "sales_report.html", context)
        else:
            # If the request method is not GET, display an error message
            messages.error(request, "You do not have permission to access this page.")
            return redirect("admin_login")
    else:
        # If the user is not a superuser, display an error message
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")
def download_sales_report(request):
    # Check if the current user is a superuser
    if request.user.is_superuser:
        # Check if the request method is GET
        if request.method == "GET":
            # Retrieve filters from the session
            filters = request.session.get("filters", {})

            # Initialize the base QuerySet to filter OrderItems that are not canceled,
            # not returned, and have a status of 'Delivered'
            sales_data = OrderItem.objects.filter(
                Q(cancel=False) & Q(return_product=False) & Q(status="Delivered")
            )

            # Apply the 'from_date' filter from the session if it exists
            if "from_date" in filters:
                sales_data = sales_data.filter(created_at__gte=filters["from_date"])

            # Apply the 'to_date' filter from the session if it exists
            if "to_date" in filters:
                sales_data = sales_data.filter(created_at__lte=filters["to_date"])

            # Apply the 'month' filter from the session if it exists
            if "month" in filters:
                year, month = map(int, filters["month"].split("-"))
                sales_data = sales_data.filter(
                    created_at__year=year, created_at__month=month
                )

            # Apply the 'year' filter from the session if it exists
            if "year" in filters:
                sales_data = sales_data.filter(created_at__year=filters["year"])

            # Apply the 'from' and 'to_date' range filter if both exist in the session
            if "from" in filters and "to_date" in filters:
                sales_data = sales_data.filter(
                    created_at__range=[filters["from"], filters["to"]]
                )

            # Retrieve overall sales data from the session
            overall_sales_count = request.session.get("overall_sales_count")
            overall_order_amount = request.session.get("overall_order_amount")
            overall_discount = request.session.get("overall_discount")

            # Check if the requested format is PDF
            if "format" in request.GET and request.GET["format"] == "pdf":
                buffer = BytesIO()

                # Create a PDF document template
                doc = SimpleDocTemplate(buffer, pagesize=letter)

                # Define styles for the PDF content
                styles = getSampleStyleSheet()
                centered_style = ParagraphStyle(
                    name="Centered", parent=styles["Heading1"], alignment=1
                )

                # Get the current date
                today_date = datetime.now().strftime("%Y-%m-%d")

                # Initialize the PDF content list
                content = []

                # Add company details to the PDF
                company_details = f"<b>Sara</b><br/>Email: shop@example.com<br/>Date: {today_date}"
                content.append(Paragraph(company_details, styles["Normal"]))
                content.append(Spacer(1, 0.5 * inch))

                # Add the sales report title
                content.append(Paragraph("<b>SALES REPORT</b><hr>", centered_style))
                content.append(Spacer(1, 0.5 * inch))

                # Create the table data for the sales report
                data = [["Order ID", "Product", "Quantity", "Total Price", "Date"]]
                for sale in sales_data:
                    formatted_date = sale.order.created_at.strftime("%a, %d %b %Y")
                    data.append(
                        [
                            sale.order.tracking_id,
                            sale.product.product.name,
                            sale.qty,
                            sale.product.product.offer_price,
                            formatted_date,
                        ]
                    )

                # Create a table from the data
                table = Table(data, repeatRows=1)
                table.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.black),
                            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                            ("TOPPADDING", (0, 0), (-1, 0), 12),
                            ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
                            ("BACKGROUND", (0, 1), (-1, -1), colors.whitesmoke),
                            ("GRID", (0, 0), (-1, -1), 1, colors.black),
                        ]
                    )
                )

                # Add the table to the content
                content.append(table)

                # Add some spacing after the table
                content.append(Spacer(1, 0.5 * inch))

                # Add overall sales data to the PDF
                overall_sales_count_text = (
                    f"<b>Overall Sales Count:</b> {overall_sales_count}"
                )
                overall_order_amount_text = (
                    f"<b>Overall Order Amount:</b> {overall_order_amount}"
                )
                overall_discount_amount_text = (
                    f"<b>Overall Discount:</b> {overall_discount}"
                )

                content.append(Paragraph(overall_sales_count_text, styles["Normal"]))
                content.append(Paragraph(overall_order_amount_text, styles["Normal"]))
                content.append(
                    Paragraph(overall_discount_amount_text, styles["Normal"])
                )

                # Build the PDF document with the content
                doc.build(content)

                # Generate the PDF filename with a timestamp
                current_time = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
                file_name = f"Sales_Report_{current_time}.pdf"

                # Prepare the HTTP response with the PDF content
                response = HttpResponse(
                    buffer.getvalue(), content_type="application/pdf"
                )
                response["Content-Disposition"] = f'attachment; filename="{file_name}"'

                return response

            # Check if the requested format is Excel
            elif "format" in request.GET and request.GET["format"] == "excel":
                output = BytesIO()
                
                # Create an in-memory Excel workbook
                workbook = xlsxwriter.Workbook(output, {"in_memory": True})
                worksheet = workbook.add_worksheet("Sales Report")

                # Define column headings
                headings = ["Product", "Quantity", "Total Price", "Date"]
                header_format = workbook.add_format({"bold": True})
                for col, heading in enumerate(headings):
                    worksheet.write(0, col, heading, header_format)

                # Populate the worksheet with sales data
                for row, sale in enumerate(sales_data, start=1):
                    formatted_date = sale.order.created_at.strftime("%a, %d %b %Y")
                    worksheet.write(row, 0, sale.product.product.name)
                    worksheet.write(row, 1, sale.qty)
                    worksheet.write(row, 2, sale.product.product.offer_price)
                    worksheet.write(row, 3, formatted_date)

                # Close the workbook
                workbook.close()

                # Generate the Excel filename with a timestamp
                current_time = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
                file_name = f"Sales_Report_{current_time}.xlsx"

                # Prepare the HTTP response with the Excel content
                response = HttpResponse(
                    output.getvalue(),
                    content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                response["Content-Disposition"] = f'attachment; filename="{file_name}"'

                return response
            else:
                # If the format is not recognized, redirect to the sales report page
                return redirect("sales_report")
        else:
            # If the request method is not GET, display an error message
            messages.error(request, "You do not have permission to access this page.")
            return redirect("admin_login")
    else:
        # If the user is not a superuser, display an error message
        messages.error(request, "You do not have permission to access this page.")
        return redirect("admin_login")"""
