from urllib.parse import urlencode
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Count
from django.utils.crypto import get_random_string
import re
import logging
from decimal import Decimal, ROUND_HALF_UP
from accounts.models import *
from admin_app.models import *
from cart_app.models import *
from django.core.exceptions import ObjectDoesNotExist  # Import for handling specific object not found cases
from django.http import JsonResponse  # Import for returning JSON responses
from django.shortcuts import render, redirect, HttpResponse, get_object_or_404
from django.http import JsonResponse
from .models import *
from django.contrib import messages, auth
from admin_app.models import *
from accounts.models import *
from django.views.decorators.cache import never_cache
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.utils.crypto import get_random_string
import razorpay # type: ignore
import stripe
from django.conf import settings
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.db import transaction
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from datetime import timedelta
import re
import logging
from django.db.models import Q
from django.db import transaction, IntegrityError
from django.contrib import messages
from django.shortcuts import redirect
from django.db.models import Sum ,F
from django.utils import timezone
from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from datetime import timedelta
from .models import OrderItem
from .forms import ReturnOrderForm, reason_text






def custom_404(request, exception):
    return render(request, "404.html", status=404)
def clear_coupon_session(request):
    if request.session.get("coupon_applied", False):
        del request.session["coupon_applied"]
        del request.session["coupon_name"]
        del request.session["coupon_discount_percentage"]
        del request.session["discounted_price"]
        messages.warning(request, "Coupon has been removed due to changes in the cart.")


from django.utils import timezone

@never_cache
@login_required(login_url="login")
def shop_cart(request):
    if request.user.is_authenticated:
        user = Customer.objects.get(user=request.user.pk)
        customer = User_Cart.objects.get(customer=user)
        cart_items = CartItem.objects.filter(
            user_cart=customer,
            product__product__is_listed=True,
            product__product__is_deleted=False,
        ).distinct()

        sub_total = 0
        cart_item_offers = []
        for item in cart_items:
            product = item.product.product
            # Fetch active category offer, if any
            category_offer = CategoryOffer.objects.filter(
                category=product.category,
                is_active=True,
                start_date__lte=timezone.now().date(),
                end_date__gte=timezone.now().date()
            ).first()

            # Determine the best discount to apply
            if category_offer and category_offer.discount_percentage > product.percentage:
                offer_percentage = category_offer.discount_percentage
                applied_offer = "Category Offer"
            else:
                offer_percentage = product.percentage
                applied_offer = "Product Offer"

            # Calculate the offer price
            offer_price = product.price - (offer_percentage * product.price / 100)

            # Calculate the total price for this item
            total_price = item.total_price  # whole rupees, the same as checkout
            sub_total += total_price

            # Save the offer information for this item
            cart_item_offers.append({
                "item": item,
                "applied_offer": applied_offer,
                "offer_percentage": offer_percentage,
                "offer_price": offer_price,
                "total_price": total_price,
                "category_offer": category_offer,  # Ensure this is included
            })

        total = sub_total

        total_quantity = sum(i.quantity for i in cart_items)
        if total_quantity >= 5:
            shipping_fee = "Free"
        else:
            shipping_fee = 99

        if shipping_fee == 99:
            total += shipping_fee

        context = {
            "cart_items": cart_items,
            "cart_item_offers": cart_item_offers,
            "sub_total": sub_total,
            "total": total,
            "shipping_fee": shipping_fee,
            "pieces": total_quantity,
        }

        return render(request, "shop_cart.html", context)
    else:
        return redirect("login")



@never_cache
@login_required(login_url="login")
@require_POST
def add_to_cart(request, pro_id):
    """Add a product. The pop-up asks in the background and gets the details back as JSON."""
    in_background = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    def fail(message):
        if in_background:
            return JsonResponse({"status": "error", "message": message}, status=400)
        messages.error(request, message)
        return redirect("product_detail", pro_id)

    customer = Customer.objects.filter(user=request.user).first()
    if not customer:
        return fail("User information is missing.")
    product = ProductColorImage.objects.filter(id=pro_id, is_deleted=False, product__is_deleted=False).first()
    if not product:
        return fail("Product does not exist.")
    if not (product.is_listed and product.product.is_listed):
        return fail("This product is out of stock.")

    selected_size = request.POST.get("size")
    size = ProductSize.objects.filter(productcolor=product, size=selected_size, is_deleted=False).first()
    if not size:
        return fail("Please choose an available size.")
    try:
        quantity = int(request.POST.get("quantity", 0))
    except ValueError:
        quantity = 0
    if quantity <= 0:
        return fail("Please choose a quantity.")
    if size.quantity < quantity:
        return fail(f"Only {size.quantity} left in this size.")

    user_cart, _ = User_Cart.objects.get_or_create(customer=customer)
    if CartItem.objects.filter(user_cart=user_cart, product=product, product_size=selected_size).exists():
        return fail("Product already in cart.")
    item = CartItem.objects.create(
        user_cart=user_cart, product=product, quantity=quantity, product_size=selected_size
    )

    if not in_background:
        messages.success(request, "Product added to cart.")
        return redirect("shop_cart")
    cart_items = list(CartItem.objects.filter(
        user_cart=user_cart, product__product__is_listed=True, product__product__is_deleted=False
    ))
    return JsonResponse({
        "status": "success",
        "name": product.product.name,
        "image": product.image1.url,
        "details": f"{product.color} \u00b7 Size {item.product_size} \u00b7 Qty {item.quantity}",
        "price": item.total_price,
        "count": len(cart_items),
        "subtotal": sum(row.total_price for row in cart_items),
    })

@never_cache
@login_required(login_url="login")
@require_POST
def delete_cart_items(request, pro_id):
    try:
        cart_item = CartItem.objects.get(
            id=pro_id,
            user_cart__customer__user=request.user,
        )
        cart_item.delete()
        messages.success(request, "Product removed from cart.")
    except CartItem.DoesNotExist:
        messages.error(request, "Cart item does not exist.")
    return redirect("shop_cart")



logger = logging.getLogger(__name__)  # Set up a logger for error logging

@never_cache
@login_required(login_url="login")
@require_POST
def update_total_price(request):
    cart_item_id = request.POST.get("cart_item_id")
    try:
        new_quantity = int(request.POST.get("new_quantity"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Quantity must be a positive integer."}, status=400)
    if new_quantity < 1:
        return JsonResponse({"error": "Quantity must be a positive integer."}, status=400)

    try:
        cart_item = CartItem.objects.get(
            id=cart_item_id,
            user_cart__customer__user=request.user,
        )
        product_size = ProductSize.objects.get(
            productcolor=cart_item.product, size=cart_item.product_size
        )

        if new_quantity > product_size.quantity:
            return JsonResponse(
                {
                    "error": f"There is only {product_size.quantity} quantity of this product size {cart_item.product_size} available."
                },
                status=400,
            )

        cart_item.quantity = new_quantity
        cart_item.save()

        clear_coupon_session(request)

        user = Customer.objects.get(user=request.user.pk)
        customer_cart = User_Cart.objects.get(customer=user)
        cart_items = CartItem.objects.filter(user_cart=customer_cart).distinct()

        sub_total = sum(item.total_price for item in cart_items)
        total_quantity = sum(item.quantity for item in cart_items)

        if total_quantity >= 5:
            shipping_fee = "Free"
        else:
            shipping_fee = 99

        if shipping_fee == "Free":
            total = sub_total
        else:
            total = sub_total + shipping_fee

        return JsonResponse(
            {
                "new_total_price": cart_item.total_price,
                "subtotal": sub_total,
                "total": total,
                "shipping_fee": shipping_fee,
                "pieces": total_quantity,
            }
        )
    except CartItem.DoesNotExist:
        return JsonResponse({"error": "Cart item does not exist"}, status=404)
    except ProductSize.DoesNotExist:
        return JsonResponse({"error": "Product size does not exist"}, status=404)
    except Exception as e:
        logger.error(f"Error updating total price: {e}")
        return JsonResponse({"error": str(e)}, status=500)



@login_required(login_url="login")
@require_GET
def check_stock(request):
    if request.method == "GET":
        cart_item_id = request.GET.get("cart_item_id")  # Get cart item ID from the GET data

        # Validate that the cart_item_id is present
        if not cart_item_id:
            return JsonResponse({"error": "Cart item ID is required"}, status=400)  # Return error if cart item ID is missing

        try:
            # Attempt to retrieve the CartItem object based on the cart_item_id
            cart_item = CartItem.objects.get(
                id=cart_item_id,
                user_cart__customer__user=request.user,
            )
        except CartItem.DoesNotExist:
            return JsonResponse({"error": "Cart item does not exist"}, status=404)  # Return error if cart item is not found

        try:
            # Retrieve the ProductSize object that matches the cart item's product and size
            product_size = ProductSize.objects.get(
                productcolor=cart_item.product, size=cart_item.product_size
            )
            return JsonResponse({"available_quantity": product_size.quantity})  # Return the available quantity in JSON format
        except ProductSize.DoesNotExist:
            return JsonResponse({"error": "Product size does not exist"}, status=404)  # Handle case where the product size is missing
        except Exception as e:
            logger.error(f"Unexpected error: {str(e)}")  # Log the unexpected error
            return JsonResponse({"error": f"An unexpected error occurred: {str(e)}"}, status=500)  # Return the error message in JSON format

    return JsonResponse({"error": "Invalid request method"}, status=400)  # Handle invalid request methods






#xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
@never_cache
@login_required(login_url="login")
@require_POST
def add_address_checkout(request):
    from accounts.views import address_problem, already_saved

    if request.method == "POST":
        user = User.objects.get(pk=request.user.pk)
        first_name = request.POST.get("first_name")
        last_name = request.POST.get("last_name")
        email = request.POST.get("email")
        city = request.POST.get("city")
        state = request.POST.get("state")
        country = request.POST.get("country")
        postal_code = request.POST.get("postal_code")
        house_name = request.POST.get("house_name")
        mobile_number = request.POST.get("mobile_number")

        if not all(
            [
                first_name,
                last_name,
                email,
                city,
                state,
                country,
                postal_code,
                house_name,
                mobile_number,
            ]
        ):
            messages.error(request, "Please fill up all the fields.")
            return redirect("checkout")

        problem = address_problem(request.POST)
        if problem:
            messages.error(request, problem)
            return redirect("checkout")
        if already_saved(user, request.POST):
            messages.error(request, "You have already saved this address.")
            return redirect("checkout")

        address = Address.objects.create(
            user=user,
            first_name=first_name,
            last_name=last_name,
            email=email,
            city=city,
            state=state,
            country=country,
            postal_code=postal_code,
            house_name=house_name,
            phone_number=mobile_number,
        )
        messages.success(request, "user address created successfully.")
        return redirect("checkout")

"""def checkout(request):
    try:
        today = timezone.now()
        if request.user.is_authenticated:
            user = Customer.objects.get(user=request.user.pk)
            cart = CartItem.objects.filter(user_cart__customer=user)

            if not cart.exists():
                messages.error(request, "Your cart is empty.")
                return redirect("shop_cart")

            for item in cart:
                try:
                    product_size = ProductSize.objects.get(
                        productcolor=item.product, size=item.product_size
                    )
                except ProductSize.DoesNotExist:
                    messages.error(
                        request,
                        f"Size {item.product_size} for product {item.product.product.name} not found.",
                    )
                    return redirect("shop_cart")

                if item.quantity > product_size.quantity:
                    messages.error(
                        request,
                        f"Selected quantity for {item.product.product.name} exceeds available stock.",
                    )
                    return redirect("shop_cart")

            # Calculate the subtotal (product total)
            sub_total = sum(price.total_price for price in cart)

            # Calculate shipping fee
            cart_qty = sum(item.quantity for item in cart)
            shipping_fee = 0 if cart_qty >= 5 else 99  # Free shipping from 5 items, as in place_order

            # Initial total including shipping fee
            total = sub_total + shipping_fee

            # Initialize discount values
            discount_amount = 0
            total_after_discount = total

            # Filter active coupons
            coupons = Coupon.objects.filter(
                is_active=True,
                expiry_date__gt=today,
                minimum_amount__lte=sub_total,
                maximum_amount__gte=sub_total,
            )

            if request.method == "POST":
                get_coupon = request.POST.get("coupon_code")
                action = request.POST.get("action")

                if action == "remove_coupon":
                    if request.session.get("coupon_applied", False):
                        # Clear coupon-related session data
                        request.session.pop("coupon_applied", None)
                        request.session.pop("coupon_name", None)
                        request.session.pop("coupon_discount_percentage", None)
                        request.session.pop("discounted_price", None)
                        request.session.pop("total_after_discount", None)
                        messages.success(request, "Coupon has been removed successfully.")
                    else:
                        messages.error(request, "No coupon has been applied.")
                    return redirect("checkout")

                if get_coupon:
                    if request.session.get("coupon_applied", False):
                        messages.error(request, "You have already applied a Coupon.")
                        return redirect("checkout")

                    cpn = Coupon.objects.filter(
                        coupon_code=get_coupon, is_active=True
                    ).first()

                    if not cpn:
                        messages.error(request, "Invalid coupon code.")
                        return redirect("checkout")

                    if cpn.expiry_date <= today:
                        messages.error(request, "The coupon has expired.")
                        return redirect("checkout")

                    usage_count = Order.objects.filter(
                        customer=user, coupon_name=cpn.coupon_name
                    ).count()

                    if usage_count >= cpn.usage_limit:
                        messages.error(
                            request,
                            "You have already used this coupon the maximum number of times.",
                        )
                        return redirect("checkout")

                    if sub_total >= cpn.minimum_amount and sub_total <= cpn.maximum_amount:
                        # Calculate the discount amount based on the sub_total (not including shipping)
                        discount_amount = (sub_total * cpn.discount_percentage) / 100

                        # Apply the discount to the subtotal
                        total_after_discount = sub_total - discount_amount

                        # Add the shipping fee back after applying the discount
                        total_after_discount += shipping_fee

                        # Store coupon details in session
                        request.session["coupon_applied"] = True
                        request.session["coupon_name"] = cpn.coupon_name
                        request.session["coupon_discount_percentage"] = cpn.discount_percentage
                        request.session["discounted_price"] = round(discount_amount, 2)
                        request.session["total_after_discount"] = round(total_after_discount, 2)

                        messages.success(request, "Coupon has been applied successfully.")
                    else:
                        messages.error(
                            request,
                            f"Your total must be between ₹ {cpn.minimum_amount} and ₹ {cpn.maximum_amount} to apply this coupon.",
                        )
                        return redirect("checkout")

            # Check if the coupon was applied and adjust the total
            coupon_applied = request.session.get("coupon_applied", False)
            if coupon_applied:
                total_after_discount = request.session.get("total_after_discount", total)
            else:
                total_after_discount = total  # No discount applied

            # Get cart items, addresses, and other context data
            custom = Customer.objects.get(user=request.user.pk)
            user_cart = User_Cart.objects.get(customer=custom)
            cart_items = CartItem.objects.filter(user_cart=user_cart)
            addresses = Address.objects.filter(user=request.user, is_deleted=False)

            # Prepare the context for the template
            context = {
                "cartitems": cart_items,
                "addresses": addresses,
                "total": round(total_after_discount, 2),
                "sub_total": round(sub_total, 2),
                "shipping_fee": shipping_fee,
                "coupons": coupons,
                "discount_amount": round(discount_amount, 2) if coupon_applied else 0,
                "coupon_applied": coupon_applied,
                "razorpay_key_id": _public_razorpay_key_id(),
            }

            return render(request, "checkout.html", context)
        else:
            return redirect("login")
    except Exception as e:
        messages.error(request, f"Something went wrong. Please try again. Error: {str(e)}")
        return redirect("checkout")"""

STRIPE_METHODS = {"Stripe INR": "inr", "Stripe USD": "usd"}

COUPON_SESSION_KEYS = (
    "coupon_applied",
    "coupon_name",
    "coupon_discount_percentage",
    "discounted_price",
    "total_after_discount",
)


def _forget_coupon(request):
    for key in COUPON_SESSION_KEYS:
        request.session.pop(key, None)


def _usable_coupons(subtotal):
    """Active coupons for this subtotal. An empty expiry date means no expiry."""
    return Coupon.objects.filter(
        Q(expiry_date__isnull=True) | Q(expiry_date__gt=timezone.now()),
        is_active=True,
        minimum_amount__lte=subtotal,
        maximum_amount__gte=subtotal,
    )


def _coupon_limit_reached(customer, coupon):
    """An empty usage limit means unlimited. Unpaid Stripe attempts do not count."""
    if coupon.usage_limit is None:
        return False
    used = (
        Order.objects.filter(customer=customer, coupon_name=coupon.coupon_name)
        .exclude(payment_method__in=list(STRIPE_METHODS), paid=False)
        .count()
    )
    return used >= coupon.usage_limit


def _coupon_discount(coupon, subtotal):
    return int(
        (
            Decimal(subtotal) * Decimal(coupon.discount_percentage) / Decimal(100)
        ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )


def _stripe_charge_amount(total_inr, currency):
    amount = Decimal(total_inr)
    if currency == "usd":
        if settings.USD_INR_RATE <= 0:
            raise ValueError("USD_INR_RATE must be greater than zero.")
        amount = amount / settings.USD_INR_RATE
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def checkout(request):
    try:
        today = timezone.now()
        if request.user.is_authenticated:
            user = Customer.objects.get(user=request.user.pk)
            cart = CartItem.objects.filter(user_cart__customer=user)

            if not cart.exists():
                messages.error(request, "Your cart is empty.")
                return redirect("shop_cart")

            for item in cart:
                try:
                    product_size = ProductSize.objects.get(
                        productcolor=item.product, size=item.product_size
                    )
                except ProductSize.DoesNotExist:
                    messages.error(
                        request,
                        f"Size {item.product_size} for product {item.product.product.name} not found.",
                    )
                    return redirect("shop_cart")

                if item.quantity > product_size.quantity:
                    messages.error(
                        request,
                        f"Selected quantity for {item.product.product.name} exceeds available stock.",
                    )
                    return redirect("shop_cart")

            # Calculate the subtotal (product total)
            sub_total = sum(price.total_price for price in cart)

            # Calculate shipping fee
            cart_qty = sum(item.quantity for item in cart)
            shipping_fee = 0 if cart_qty >= 5 else 99  # Shipping fee is free if cart_qty >= 5

            # Coupons that can be used for this subtotal
            coupons = _usable_coupons(sub_total)

            if request.method == "POST":
                get_coupon = request.POST.get("coupon_code")
                action = request.POST.get("action")

                if action == "remove_coupon":
                    if request.session.get("coupon_applied", False):
                        # Clear coupon-related session data
                        request.session.pop("coupon_applied", None)
                        request.session.pop("coupon_name", None)
                        request.session.pop("coupon_discount_percentage", None)
                        request.session.pop("discounted_price", None)
                        request.session.pop("total_after_discount", None)
                        messages.success(request, "Coupon has been removed successfully.")
                    else:
                        messages.error(request, "No coupon has been applied.")
                    return redirect("checkout")

                if get_coupon:
                    if request.session.get("coupon_applied", False):
                        messages.error(request, "You have already applied a Coupon.")
                        return redirect("checkout")

                    cpn = Coupon.objects.filter(
                        coupon_code=get_coupon, is_active=True
                    ).first()

                    if not cpn:
                        messages.error(request, "Invalid coupon code.")
                        return redirect("checkout")

                    if cpn.expiry_date and cpn.expiry_date <= today:
                        messages.error(request, "The coupon has expired.")
                        return redirect("checkout")

                    if _coupon_limit_reached(user, cpn):
                        messages.error(
                            request,
                            "You have already used this coupon the maximum number of times.",
                        )
                        return redirect("checkout")

                    if sub_total >= cpn.minimum_amount and sub_total <= cpn.maximum_amount:
                        request.session["coupon_applied"] = True
                        request.session["coupon_name"] = cpn.coupon_name
                        request.session["coupon_discount_percentage"] = cpn.discount_percentage
                        request.session["discounted_price"] = _coupon_discount(cpn, sub_total)

                        messages.success(request, "Coupon has been applied successfully.")
                        return redirect("checkout")
                    else:
                        messages.error(
                            request,
                            f"Your total must be between ₹ {cpn.minimum_amount} and ₹ {cpn.maximum_amount} to apply this coupon.",
                        )
                        return redirect("checkout")

            # Recalculate from the current cart every time the page loads
            discount_amount = 0
            coupon_applied = bool(request.session.get("coupon_applied"))
            if coupon_applied:
                applied = coupons.filter(
                    coupon_name=request.session.get("coupon_name")
                ).first()
                if applied and not _coupon_limit_reached(user, applied):
                    discount_amount = _coupon_discount(applied, sub_total)
                else:
                    _forget_coupon(request)
                    coupon_applied = False
                    messages.warning(
                        request,
                        "Your coupon was removed because it no longer applies to this order.",
                    )
            total = sub_total + shipping_fee - discount_amount

            # Get cart items, addresses, and other context data
            custom = Customer.objects.get(user=request.user.pk)
            user_cart = User_Cart.objects.get(customer=custom)
            cart_items = CartItem.objects.filter(user_cart=user_cart)
            addresses = Address.objects.filter(user=request.user, is_deleted=False)

            # Prepare the context for the template
            context = {
                "cartitems": cart_items,
                "addresses": addresses,
                "total": total,
                "sub_total": sub_total,
                "shipping_fee": shipping_fee,
                "coupons": coupons,
                "discount_amount": discount_amount,
                "coupon_applied": coupon_applied,
                "stripe_enabled": _stripe_is_configured(),
                "total_usd": _stripe_charge_amount(total, "usd"),
            }

            return render(request, "checkout.html", context)
        else:
            return redirect("login")
    except Exception as e:
        messages.error(request, f"Something went wrong. Please try again. Error: {str(e)}")
        return redirect("checkout")



razorpay_client = razorpay.Client(
    auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
)

def _razorpay_is_configured():
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)


def _public_razorpay_key_id():
    return settings.RAZORPAY_KEY_ID if _razorpay_is_configured() else ""


from django.utils.crypto import get_random_string

def generate_unique_transaction_id():
    while True:
        transaction_id = "WALLET_TRANSFER_" + get_random_string(6, "ABCLMOZ456789")
        if not Wallet_transaction.objects.filter(transaction_id=transaction_id).exists():
            return transaction_id
def generate_tracking_id():
    tk_id = get_random_string(10, "ABCDEFGHIJKLMOZ0123456789")
    while Order.objects.filter(tracking_id=tk_id).exists():
        tk_id = get_random_string(10, "ABCDEFGHIJKLMOZ0123456789")
    return tk_id
def create_order(order_data, cart_items, shipping_address_data):
    order = Order.objects.create(**order_data)
    Shipping_address.objects.create(order=order, **shipping_address_data)
    for cart_item in cart_items:
        order_item = OrderItem.objects.create(
            order=order,
            status="Order Placed",
            product=cart_item.product,
            each_price=cart_item.product.product.offer_price,
            qty=cart_item.quantity,
            size=cart_item.product_size,
        )
        product_size = ProductSize.objects.get(
            productcolor=cart_item.product, size=cart_item.product_size
        )
        product_size.quantity -= cart_item.quantity
        product_size.save()
    return order
def handle_cart_and_coupon(request, coupon_applied, coupon_name, discounted_price):
    if coupon_applied:
        used_coupon = Coupon.objects.filter(coupon_name=coupon_name).first()
        if used_coupon:
            used_coupon.used_count += 1
            used_coupon.save()
    keys_to_delete = [
        "coupon_applied",
        "coupon_name",
        "coupon_discount_percentage",
        "discounted_price",
    ]
    for key in keys_to_delete:
        if key in request.session:
            del request.session[key]
    CartItem.objects.filter(user_cart__customer=Customer.objects.get(user=request.user.pk)).delete()
# Initialize Razorpay client with authentication credentials
razorpay_client = razorpay.Client(
    auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
)

RAZORPAY_CURRENCY = "INR"


def initiate_payment(amount_paise, local_order_id, receipt):
    if not _razorpay_is_configured():
        raise RuntimeError("Razorpay is not configured.")
    data = {
        "amount": amount_paise,
        "currency": RAZORPAY_CURRENCY,
        "payment_capture": 1,
        "receipt": receipt,
        "notes": {"local_order_id": str(local_order_id)},
    }
    return razorpay_client.order.create(data=data)


def _cart_signature(cart_items):
    return sorted(
        (item.product_id, item.product_size, item.quantity)
        for item in cart_items
    )


def _order_matches_checkout(
    order, address, cart_items, subtotal, shipping_fee, total,
    coupon_name, coupon_discount_percentage, discounted_price,
):
    order_lines = OrderItem.objects.filter(order=order).values_list(
        "product_id", "size", "qty", "each_price"
    )
    normalize_line = lambda product_id, size, quantity, price: (
        product_id or 0,
        size or "",
        quantity or 0,
        Decimal(str(price or 0)),
    )
    order_lines = sorted(
        normalize_line(product_id, size, quantity, price)
        for product_id, size, quantity, price in order_lines
    )
    cart_lines = sorted(
        (
            item.product_id,
            item.product_size,
            item.quantity,
            Decimal(str(item.product.product.offer_price)),
        )
        for item in cart_items
    )
    return (
        order.address_id == address.id
        and order.subtotal == subtotal
        and order.shipping_charge == shipping_fee
        and order.total == total
        and order.coupon_name == coupon_name
        and order.coupon_discount_percentage == coupon_discount_percentage
        and order.discounted_price == discounted_price
        and order_lines == cart_lines
    )


def _save_shipping_address(order, address):
    return Shipping_address.objects.create(
        order=order,
        first_name=address.first_name,
        last_name=address.last_name,
        email=address.email,
        phone_number=address.phone_number,
        house_name=address.house_name,
        postal_code=address.postal_code,
        city=address.city,
        state=address.state,
        country=address.country,
    )


def _prepare_razorpay_order(
    customer, address, cart_items, subtotal, shipping_fee, total,
    tracking_id, coupon_applied, coupon_name, coupon_discount_percentage,
    discounted_price,
):
    existing_order = None
    pending_orders = (
        Order.objects.select_for_update()
        .filter(
            customer=customer,
            payment_method="Razorpay",
            paid=False,
            payment__success=False,
        )
        .order_by("-created_at")
    )
    for candidate in pending_orders:
        if _order_matches_checkout(
            candidate,
            address,
            cart_items,
            subtotal,
            shipping_fee,
            total,
            coupon_name,
            coupon_discount_percentage,
            discounted_price,
        ):
            existing_order = candidate
            break

    if existing_order:
        order = existing_order
        payment = order.payment
        if order.payment_transaction_id:
            if not order.payment_transaction_id.startswith("order_"):
                return None, None, "A secure payment order is unavailable."
            payment.pending = True
            payment.failed = False
            payment.save(update_fields=["pending", "failed"])
            order.status = "Pending"
            order.save(update_fields=["status"])
            return order, order.payment_transaction_id, None
    else:
        payment = Payment.objects.create(
            method_name="Razorpay",
            amount=Decimal(total),
            pending=True,
            failed=False,
            success=False,
        )
        order = Order.objects.create(
            customer=customer,
            address=address,
            payment_method="Razorpay",
            subtotal=subtotal,
            shipping_charge=shipping_fee,
            total=total,
            paid=False,
            tracking_id=tracking_id,
            coupon_applied=coupon_applied,
            coupon_name=coupon_name,
            coupon_discount_percentage=coupon_discount_percentage,
            discounted_price=discounted_price,
            payment=payment,
            status="Pending",
        )
        _save_shipping_address(order, address)
        for cart_item in cart_items:
            OrderItem.objects.create(
                order=order,
                status="Pending",
                product=cart_item.product,
                each_price=cart_item.product.product.offer_price,
                qty=cart_item.quantity,
                size=cart_item.product_size,
            )

    try:
        amount_paise = total * 100
        provider_order = initiate_payment(
            amount_paise, order.pk, order.tracking_id
        )
        provider_order_id = provider_order.get("id")
        if (
            not provider_order_id
            or provider_order.get("amount") != amount_paise
            or provider_order.get("currency") != RAZORPAY_CURRENCY
        ):
            raise ValueError("Razorpay returned an invalid order.")
    except Exception:
        payment.pending = False
        payment.failed = True
        payment.save(update_fields=["pending", "failed"])
        order.status = "Payment Failed"
        order.save(update_fields=["status"])
        logging.exception("Razorpay order creation failed for local order %s", order.pk)
        return None, None, "Payment could not be started. Please try again."

    order.payment_transaction_id = provider_order_id
    order.save(update_fields=["payment_transaction_id"])
    return order, provider_order_id, None


def _consume_coupon_for_order(request, order):
    if not order.coupon_applied or not order.coupon_name:
        return
    coupon = Coupon.objects.select_for_update().filter(
        coupon_name=order.coupon_name
    ).first()
    if coupon:
        coupon.used_count += 1
        coupon.save(update_fields=["used_count"])
    if request.session.get("coupon_name") == order.coupon_name:
        for key in (
            "coupon_applied",
            "coupon_name",
            "coupon_discount_percentage",
            "discounted_price",
            "total_after_discount",
        ):
            request.session.pop(key, None)


def _clear_cart_after_payment(order, order_items):
    cart_items = list(
        CartItem.objects.select_for_update().filter(
            user_cart__customer=order.customer
        )
    )
    order_signature = sorted(
        (item.product_id, item.size, item.qty) for item in order_items
    )
    if _cart_signature(cart_items) == order_signature:
        CartItem.objects.filter(pk__in=[item.pk for item in cart_items]).delete()


def _finalize_verified_payment(request, order, payment, payment_id):
    order_items = list(
        OrderItem.objects.select_for_update().filter(order=order)
    )
    quantities = {}
    for item in order_items:
        key = (item.product_id, item.size)
        quantities[key] = quantities.get(key, 0) + item.qty

    locked_sizes = []
    inventory_available = bool(order_items)
    for (product_id, size), quantity in quantities.items():
        product_size = (
            ProductSize.objects.select_for_update()
            .filter(productcolor_id=product_id, size=size)
            .first()
        )
        if not product_size or product_size.quantity < quantity:
            inventory_available = False
            break
        locked_sizes.append((product_size, quantity))

    payment.transaction_id = payment_id
    payment.paid_at = timezone.now()
    payment.pending = False
    payment.failed = False
    payment.success = True
    payment.save(
        update_fields=[
            "transaction_id", "paid_at", "pending", "failed", "success"
        ]
    )
    order.paid = True
    _consume_coupon_for_order(request, order)

    if inventory_available:
        for product_size, quantity in locked_sizes:
            product_size.quantity -= quantity
            product_size.save(update_fields=["quantity"])
        order.status = "Order Placed"
        for item in order_items:
            item.status = "Order Placed"
            item.save(update_fields=["status"])
        _clear_cart_after_payment(order, order_items)
    else:
        order.status = "Pending"
        logging.error(
            "Verified Razorpay payment for order %s but inventory is unavailable",
            order.pk,
        )

    order.save(update_fields=["paid", "status"])
    return inventory_available


def _verify_and_complete_razorpay_payment(request):
    if not _razorpay_is_configured():
        return JsonResponse(
            {
                "status": "failure",
                "message": "Razorpay payments are currently unavailable.",
            },
            status=503,
        )

    local_order_id = request.POST.get("local_order_id")
    provider_order_id = request.POST.get("razorpay_order_id")
    payment_id = request.POST.get("razorpay_payment_id")
    signature = request.POST.get("razorpay_signature")
    if not all((local_order_id, provider_order_id, payment_id, signature)):
        return JsonResponse(
            {"status": "failure", "message": "Payment verification data is incomplete."},
            status=400,
        )
    if not local_order_id.isdecimal():
        return JsonResponse(
            {"status": "failure", "message": "Order not found."}, status=404
        )

    try:
        order = (
            Order.objects.select_for_update()
            .get(
                pk=local_order_id,
                customer__user=request.user,
                payment_method="Razorpay",
                payment__method_name="Razorpay",
            )
        )
    except (Order.DoesNotExist, ValueError):
        return JsonResponse(
            {"status": "failure", "message": "Order not found."}, status=404
        )

    payment = Payment.objects.select_for_update().get(pk=order.payment_id)
    if (
        not order.payment_transaction_id
        or not order.payment_transaction_id.startswith("order_")
        or provider_order_id != order.payment_transaction_id
    ):
        return JsonResponse(
            {"status": "failure", "message": "Payment order does not match."},
            status=400,
        )
    if not order.paid and not (payment.pending or payment.failed):
        return JsonResponse(
            {"status": "failure", "message": "Order is not eligible for payment."},
            status=409,
        )

    params_dict = {
        "razorpay_order_id": provider_order_id,
        "razorpay_payment_id": payment_id,
        "razorpay_signature": signature,
    }
    try:
        razorpay_client.utility.verify_payment_signature(params_dict)
    except razorpay.errors.SignatureVerificationError:
        return JsonResponse(
            {"status": "failure", "message": "Payment signature is invalid."},
            status=400,
        )

    expected_amount = int(Decimal(order.total) * 100)
    if payment.amount != Decimal(order.total):
        return JsonResponse(
            {"status": "failure", "message": "Stored payment amount is invalid."},
            status=409,
        )
    try:
        provider_order = razorpay_client.order.fetch(provider_order_id)
        provider_payment = razorpay_client.payment.fetch(payment_id)
    except Exception:
        logging.exception("Razorpay verification fetch failed for order %s", order.pk)
        return JsonResponse(
            {"status": "failure", "message": "Payment status could not be verified."},
            status=503,
        )

    if not isinstance(provider_order, dict) or not isinstance(provider_payment, dict):
        return JsonResponse(
            {"status": "failure", "message": "Payment status could not be verified."},
            status=503,
        )
    notes = provider_order.get("notes") or {}
    if not isinstance(notes, dict):
        return JsonResponse(
            {"status": "failure", "message": "Payment does not match this order."},
            status=400,
        )
    if (
        provider_order.get("id") != provider_order_id
        or provider_order.get("amount") != expected_amount
        or provider_order.get("currency") != RAZORPAY_CURRENCY
        or provider_order.get("receipt") != order.tracking_id
        or str(notes.get("local_order_id")) != str(order.pk)
        or provider_payment.get("id") != payment_id
        or provider_payment.get("order_id") != provider_order_id
        or provider_payment.get("amount") != expected_amount
        or provider_payment.get("currency") != RAZORPAY_CURRENCY
    ):
        return JsonResponse(
            {"status": "failure", "message": "Payment does not match this order."},
            status=400,
        )

    provider_status = provider_payment.get("status")
    if order.paid:
        if (
            payment.success
            and payment.transaction_id == payment_id
            and provider_status == "captured"
            and provider_payment.get("captured") is True
        ):
            return JsonResponse({"status": "success", "duplicate": True})
        return JsonResponse(
            {"status": "failure", "message": "Order has already been paid."},
            status=409,
        )
    if provider_status == "failed":
        payment.pending = False
        payment.failed = True
        payment.save(update_fields=["pending", "failed"])
        order.status = "Payment Failed"
        order.save(update_fields=["status"])
        return JsonResponse(
            {"status": "failure", "message": "Payment was not successful."},
            status=402,
        )
    if provider_status != "captured" or provider_payment.get("captured") is not True:
        payment.pending = True
        payment.failed = False
        payment.save(update_fields=["pending", "failed"])
        return JsonResponse(
            {"status": "pending", "message": "Payment is not captured yet."},
            status=202,
        )

    inventory_available = _finalize_verified_payment(
        request, order, payment, payment_id
    )
    if not inventory_available:
        return JsonResponse(
            {
                "status": "paid_pending_inventory",
                "message": (
                    "Payment was verified, but stock is unavailable. "
                    "Please contact support."
                ),
            },
            status=200,
        )
    return JsonResponse({"status": "success"})



# ------------------------------ STRIPE CHECKOUT ------------------------------
# Order totals stay in rupees. Payment.amount holds the amount Stripe charges, in
# the currency named by the payment method ("Stripe INR" or "Stripe USD").

STRIPE_SESSION_LIFETIME = timedelta(minutes=35)  # Stripe's minimum is 30


def _stripe_is_configured():
    return bool(settings.STRIPE_SECRET_KEY)


def _stripe_sessions():
    client = stripe.StripeClient(
        settings.STRIPE_SECRET_KEY,
        http_client=stripe.RequestsClient(timeout=20),
        max_network_retries=1,
    )
    return client.v1.checkout.sessions


# How the Stripe payment page looks: the shop's name, colours and letters.
STRIPE_LOOK = {
    "display_name": "SARAAM",
    "background_color": "#5c0a3a",
    "button_color": "#a3164a",
    "border_style": "rounded",
    "font_family": "montserrat",
}


def _stripe_order_line(request, tracking_id, cart_items):
    """The order as shown on the Stripe page: its number, what is in it and photos."""
    items = ", ".join(
        f"{item.product.product.name} ({item.product_size}) x {item.quantity}"
        for item in cart_items
    )
    line = {"name": f"SARAAM order {tracking_id}"}
    if items:
        line["description"] = items if len(items) <= 300 else items[:297] + "..."
    # Stripe has to download the photos, so they only work on the hosted (https) shop.
    if request.is_secure():
        photos = [
            request.build_absolute_uri(item.product.image1.url)
            for item in cart_items
            if item.product.image1
        ]
        if photos:
            line["images"] = photos[:8]
    return line


def _start_stripe_payment(
    request, customer, address, cart_items, payment_method, subtotal,
    shipping_fee, total, tracking_id, coupon, discounted_price, popup=False,
):
    """Create a pending order and its Stripe payment.

    The customer pays in a small pop-up on our checkout page. The full Stripe page
    is only the backup, for a browser that cannot open the pop-up.
    """
    currency = STRIPE_METHODS[payment_method]
    amount = _stripe_charge_amount(total, currency)
    payment = Payment.objects.create(method_name=payment_method, amount=amount)
    order = Order.objects.create(
        customer=customer,
        address=address,
        payment_method=payment_method,
        payment=payment,
        subtotal=subtotal,
        shipping_charge=shipping_fee,
        total=total,
        tracking_id=tracking_id,
        coupon_applied=coupon is not None,
        coupon_name=coupon.coupon_name if coupon else None,
        coupon_discount_percentage=coupon.discount_percentage if coupon else 0,
        discounted_price=discounted_price,
        status="Pending",
    )
    _save_shipping_address(order, address)
    for cart_item in cart_items:
        OrderItem.objects.create(
            order=order,
            status="Pending",
            product=cart_item.product,
            each_price=cart_item.product.product.offer_price,
            qty=cart_item.quantity,
            size=cart_item.product_size,
        )

    params = {
        "mode": "payment",
        "allowed_payment_method_types": ["card"],
        "adaptive_pricing": {"enabled": False},
        "client_reference_id": str(order.pk),
        "customer_email": customer.user.email or None,
        "line_items": [
            {
                "quantity": 1,
                "price_data": {
                    "currency": currency,
                    "unit_amount": int(amount * 100),
                    "product_data": _stripe_order_line(request, tracking_id, cart_items),
                },
            }
        ],
        "expires_at": int((timezone.now() + STRIPE_SESSION_LIFETIME).timestamp()),
    }
    finished = (
        request.build_absolute_uri(reverse("stripe_success"))
        + "?session_id={CHECKOUT_SESSION_ID}"
    )
    cancel = reverse("stripe_cancel", args=[order.pk])
    if popup:
        params |= {"ui_mode": "elements", "return_url": finished}
    else:
        params |= {
            "submit_type": "pay",
            "branding_settings": STRIPE_LOOK,
            "custom_text": {
                "submit": {
                    "message": "Thank you for shopping with SARAAM. "
                    "You can track your order from My Orders."
                }
            },
            "success_url": finished,
            "cancel_url": request.build_absolute_uri(cancel),
        }
    session = _stripe_sessions().create(
        params=params,
        options={"idempotency_key": f"saram-order-{order.pk}-{tracking_id}"},
    )
    order.payment_transaction_id = session.id
    order.save(update_fields=["payment_transaction_id"])
    return session, cancel


def _lock_stripe_order(session_id):
    """Lock the customer first, then the order: the same sequence as place_order."""
    orders = Order.objects.filter(
        payment_transaction_id=session_id, payment_method__in=list(STRIPE_METHODS)
    )
    customer_id = orders.values_list("customer_id", flat=True).first()
    if customer_id is None:
        return None
    Customer.objects.select_for_update().get(pk=customer_id)
    return orders.select_for_update().first()


def _complete_stripe_order(request, order, session):
    """Mark a locked order paid, once, using data that came from Stripe itself."""
    if session.payment_status != "paid":
        return "unpaid"
    if order.paid:
        return "paid"
    payment = Payment.objects.select_for_update().get(pk=order.payment_id)
    if (
        session.id != order.payment_transaction_id
        or session.client_reference_id != str(order.pk)
        or session.currency != STRIPE_METHODS[order.payment_method]
        or session.amount_total != int(payment.amount * 100)
    ):
        logger.error("Stripe payment does not match local order %s", order.pk)
        return "mismatch"
    intent = session.payment_intent
    intent_id = intent if isinstance(intent, str) else intent.id
    if _finalize_verified_payment(request, order, payment, intent_id):
        return "paid"
    return "no_stock"


def _cancel_unpaid_stripe_order(order):
    if order.paid or order.status != "Pending":
        return
    order.status = "Cancelled"
    order.save(update_fields=["status"])
    Payment.objects.filter(pk=order.payment_id).update(pending=False, failed=True)
    OrderItem.objects.filter(order=order).update(status="Cancelled")


def _close_stripe_order(request, order):
    """Close an unfinished payment page, or complete the order if it was paid."""
    sessions = _stripe_sessions()
    session = sessions.retrieve(order.payment_transaction_id)
    if session.status == "open":
        sessions.expire(session.id)
    elif session.payment_status == "paid":
        return _complete_stripe_order(request, order, session)
    _cancel_unpaid_stripe_order(order)
    return "cancelled"


def _close_open_stripe_orders(request, customer):
    """Stop an old Stripe page from being paid after a new order is placed."""
    results = [
        _close_stripe_order(request, order)
        for order in Order.objects.select_for_update().filter(
            customer=customer,
            payment_method__in=list(STRIPE_METHODS),
            paid=False,
            status="Pending",
        )
    ]
    return next((result for result in results if result != "cancelled"), None)


def _stripe_result_response(request, result):
    if result == "paid":
        messages.success(request, "Payment received. Your order has been placed.")
        return redirect("order_detail")
    if result == "no_stock":
        messages.warning(
            request,
            "Payment was received, but an item is out of stock. Please contact support.",
        )
    elif result == "mismatch":
        messages.error(
            request, "We could not match this payment. Please contact support."
        )
    else:
        messages.warning(request, "Payment has not been confirmed yet.")
    return redirect("view_all_order")


@never_cache
@login_required(login_url="login")
@require_GET
def stripe_success(request):
    session_id = request.GET.get("session_id", "")
    order = get_object_or_404(
        Order,
        payment_transaction_id=session_id,
        payment_method__in=list(STRIPE_METHODS),
        customer__user=request.user,
    )
    try:
        session = _stripe_sessions().retrieve(session_id)
    except stripe.StripeError:
        logger.exception("Could not confirm Stripe payment for order %s", order.pk)
        return _stripe_result_response(request, "unpaid")
    with transaction.atomic():
        order = _lock_stripe_order(session_id)
        result = _complete_stripe_order(request, order, session)
    if order.paid and request.session.get("coupon_name") == order.coupon_name:
        _forget_coupon(request)
    return _stripe_result_response(request, result)


@never_cache
@login_required(login_url="login")
@require_GET
def stripe_cancel(request, order_id):
    order = get_object_or_404(
        Order,
        pk=order_id,
        payment_method__in=list(STRIPE_METHODS),
        customer__user=request.user,
    )
    if order.paid:
        return _stripe_result_response(request, "paid")
    try:
        with transaction.atomic():
            order = _lock_stripe_order(order.payment_transaction_id)
            result = _close_stripe_order(request, order)
    except stripe.StripeError:
        logger.exception("Could not cancel Stripe payment for order %s", order_id)
        return _stripe_result_response(request, "unpaid")
    if result != "cancelled":
        return _stripe_result_response(request, result)
    messages.info(request, "Payment was cancelled. Your cart has not changed.")
    return redirect("checkout")


@csrf_exempt  # Stripe cannot send a CSRF token; its signature is checked instead.
@require_POST
def stripe_webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse("Webhook is not configured.", status=503)
    try:
        event = stripe.Webhook.construct_event(
            request.body,
            request.headers.get("Stripe-Signature", ""),
            settings.STRIPE_WEBHOOK_SECRET,
        )
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponse(status=400)

    if event.type in ("checkout.session.completed", "checkout.session.expired"):
        session = event.data.object
        with transaction.atomic():
            order = _lock_stripe_order(session.id)
            if order is None:
                logger.warning("Stripe webhook did not match any local order.")
            elif event.type == "checkout.session.completed":
                _complete_stripe_order(request, order, session)
            else:
                _cancel_unpaid_stripe_order(order)
    return HttpResponse(status=200)


COD_LIMIT = 3000  # rupees, also shown in checkout.html


@login_required(login_url="login")
@require_POST
@transaction.atomic
def place_order(request):
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    def fail(message, status=400):
        if is_ajax:
            return JsonResponse(
                {"status": "failure", "message": message}, status=status
            )
        messages.error(request, message)
        return redirect("checkout")

    address_id = request.POST.get("select_address")
    payment_method = request.POST.get("payment_method")
    if not address_id:
        return fail("Please select an address.")
    if payment_method not in ("wallet", "COD", *STRIPE_METHODS):
        return fail("Please select a valid payment method.")

    address = Address.objects.filter(
        id=address_id, user=request.user, is_deleted=False
    ).first()
    if not address:
        return fail("Please select a valid address.")

    try:
        customer = Customer.objects.select_for_update().get(user=request.user)
    except Customer.DoesNotExist:
        return fail("Customer account was not found.", status=404)

    try:
        previous_payment = _close_open_stripe_orders(request, customer)
    except stripe.StripeError:
        logger.exception("Could not check an earlier Stripe payment")
        return fail(
            "We could not check your earlier card payment. Please try again.",
            status=503,
        )
    if previous_payment:
        if is_ajax:
            return fail("Your earlier card payment was received. See My Orders.", 409)
        return _stripe_result_response(request, previous_payment)

    cart = list(
        CartItem.objects.select_for_update(of=("self",))
        .filter(user_cart__customer=customer)
        .select_related("product__product")
    )
    if not cart:
        return fail("Your cart is empty.")

    for item in cart:
        if not item.quantity or item.quantity < 1:
            return fail("Cart quantities must be positive.")
        product_size = (
            ProductSize.objects.select_for_update()
            .filter(productcolor=item.product, size=item.product_size)
            .first()
        )
        if not product_size or item.quantity > product_size.quantity:
            return fail("A selected product size is no longer available.")

    subtotal = sum(item.total_price for item in cart)
    total_qty = sum(item.quantity for item in cart)
    shipping_fee = 0 if total_qty >= 5 else 99
    coupon_applied = bool(request.session.get("coupon_applied"))
    coupon_name = request.session.get("coupon_name") if coupon_applied else None
    coupon = None
    discounted_price = 0
    if coupon_applied:
        coupon = _usable_coupons(subtotal).filter(coupon_name=coupon_name).first()
        if not coupon:
            return fail("Your coupon is no longer valid. Please review your order.")
        if _coupon_limit_reached(customer, coupon):
            return fail("You have already used this coupon the maximum number of times.")
        discounted_price = _coupon_discount(coupon, subtotal)
    total = subtotal + shipping_fee - discounted_price
    if total <= 0:
        return fail("The order total must be greater than zero.")
    if payment_method == "COD" and total > COD_LIMIT:
        return fail(f"Cash on delivery is only available up to ₹{COD_LIMIT}. Please choose another payment.")

    tracking_id = generate_tracking_id()
    shipping_address_data = {
        "first_name": address.first_name,
        "last_name": address.last_name,
        "email": address.email,
        "phone_number": address.phone_number,
        "house_name": address.house_name,
        "postal_code": address.postal_code,
        "city": address.city,
        "state": address.state,
        "country": address.country,
    }
    coupon_discount_percentage = coupon.discount_percentage if coupon else 0

    if payment_method in STRIPE_METHODS:
        try:
            with transaction.atomic():  # undo the pending order if Stripe fails
                session, cancel_url = _start_stripe_payment(
                    request, customer, address, cart, payment_method, subtotal,
                    shipping_fee, total, tracking_id, coupon, discounted_price,
                    popup=is_ajax,
                )
        except (stripe.StripeError, ValueError):
            logger.exception("Stripe payment could not be started")
            return fail("Card payment could not be started. Please try again.", 502)
        if is_ajax:
            return JsonResponse(
                {
                    "status": "pay",
                    "client_secret": session.client_secret,
                    "publishable_key": settings.STRIPE_PUBLISHABLE_KEY,
                    "cancel_url": cancel_url,
                }
            )
        return redirect(session.url)

    if payment_method == "wallet":
        wallet = Wallet.objects.get(user=customer.user)
        if wallet.balance < total:
            return fail("Insufficient balance in your wallet.")
        transaction_id = generate_unique_transaction_id()
        payment = Payment.objects.create(
            method_name=payment_method,
            amount=total,
            transaction_id=transaction_id,
            paid_at=timezone.now(),
            pending=False,
            success=True,
        )
        order_data = {
            "customer": customer,
            "address": address,
            "payment_method": payment_method,
            "subtotal": subtotal,
            "shipping_charge": shipping_fee,
            "total": total,
            "paid": True,
            "tracking_id": tracking_id,
            "coupon_applied": coupon_applied,
            "coupon_name": coupon_name,
            "coupon_discount_percentage": coupon_discount_percentage,
            "discounted_price": discounted_price,
            "payment_transaction_id": transaction_id,
            "payment": payment,
            "status": "On Progress",
        }
        create_order(order_data, cart, shipping_address_data)
        wallet.balance -= total
        wallet.save()
        handle_cart_and_coupon(
            request, coupon_applied, coupon_name, discounted_price
        )
        messages.success(request, "Order placed successfully.")
        return redirect("order_detail")

    order_data = {
        "customer": customer,
        "address": address,
        "payment_method": payment_method,
        "subtotal": subtotal,
        "shipping_charge": shipping_fee,
        "total": total,
        "tracking_id": tracking_id,
        "coupon_applied": coupon_applied,
        "coupon_name": coupon_name,
        "coupon_discount_percentage": coupon_discount_percentage,
        "discounted_price": discounted_price,
        "status": "On Progress",
    }
    create_order(order_data, cart, shipping_address_data)
    handle_cart_and_coupon(request, coupon_applied, coupon_name, discounted_price)
    messages.success(request, "Order placed successfully.")
    return redirect("order_detail")











@login_required(login_url="login")
@require_POST
@transaction.atomic
def payment_success(request):
    return _verify_and_complete_razorpay_payment(request)


# _________________________________________________________________________________________________________________________________________

def order_detail(request):
    if request.user.is_authenticated:
        return render(request, "op.html")
    else:
        messages.error(request, "Please login first.")
        return redirect("login")


def payment_failure(request):
    return render(request, "order_payment_failed.html")


def view_all_order(request):
    if request.user.is_authenticated:
        customer = Customer.objects.get(user=request.user)
        orders = (
            Order.objects.filter(customer=customer)
            .prefetch_related("order__product__product")
            .order_by("-created_at")
        )
        shipping_addresses = (
            Shipping_address.objects.filter(order__in=orders)
            .annotate(num_orders=Count("order"))
            .distinct()
        )

        return render(
            request,
            "view_all_order.html",
            {
                "orders": orders,
                "order_addresses": shipping_addresses,
            },
        )
    else:
        return redirect("login")


def view_order(request, ord_id):
    if request.user.is_authenticated:
        customer = get_object_or_404(Customer, user=request.user)
        order = get_object_or_404(Order, pk=ord_id, customer=customer)
        
        items = OrderItem.objects.filter(order=order).order_by("-created_at")
        context = {"order": order, "items": items}
        return render(request, "view_order.html", context)
    else:
        return redirect("login")



@never_cache
@login_required(login_url="login")
def view_status(request, order_id):
    order_items = get_object_or_404(
        OrderItem,
        pk=order_id,
        order__customer__user=request.user,
    )
    total_price = order_items.each_price * order_items.qty

    if order_items.order.coupon_name:
        discount_percentage = order_items.order.coupon_discount_percentage
        discount_amount = (total_price * discount_percentage) / 100
        total_price -= discount_amount

    currentTime = timezone.now().date()

    status_info = {
        "Order Placed": {"color": "#009608", "label": "Order Placed"},
        "Shipped": {"color": "#009608", "label": "Shipped"},
        "Out for Delivery": {"color": "#009608", "label": "Out for Delivery"},
        "Delivered": {"color": "#009608", "label": "Delivered"},
    }

    context = {
        "order_items": order_items,
        "status_info": status_info,
        "return_reasons": ReturnOrderForm.REASONS,
        "currentTime": currentTime,
        "total_price": total_price,
        "discount_amount": discount_amount if order_items.order.coupon_name else 0,
    }
    return render(request, "view_status.html", context)







from django.shortcuts import render, get_object_or_404
from .models import Payment


@login_required(login_url="login")
def payment_status(request, payment_id):
    order = get_object_or_404(
        Order,
        payment_id=payment_id,
        customer__user=request.user,
    )
    context = {'payment': order.payment}
    return render(request, 'view_status.html', context)





@login_required(login_url="login")
@require_POST
def request_cancel_order(request, order_id):
    order_item = get_object_or_404(
        OrderItem,
        pk=order_id,
        order__customer__user=request.user,
    )
    if order_item.status != "Order Placed" or order_item.request_cancel or order_item.cancel:
        messages.info(request, "This order is not eligible for cancellation.")
        return redirect("view_status", order_id=order_id)

    total_price = order_item.each_price * order_item.qty
    order_item.request_cancel = True
    order_item.save()
    return render(
        request,
        "view_status.html",
        {"order_items": order_item, "total_price": total_price},
    )




@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def request_return_product(request, orderItem_id):
    seven_days = timezone.now() - timedelta(days=7)
    order_item = get_object_or_404(
        OrderItem,
        pk=orderItem_id,
        order__customer__user=request.user,
    )
    total_price = order_item.each_price * order_item.qty

    if (
        (order_item.delivered_at or order_item.created_at) <= seven_days
        or order_item.status != "Delivered"
        or order_item.request_return
        or order_item.return_product
        or order_item.return_reject_reason
    ):
        messages.info(request, "You can only request a return once, within 7 days of delivery.")
        return redirect("view_status", order_id=orderItem_id)

    if request.method == "POST":
        form = ReturnOrderForm(request.POST)
        if form.is_valid():
            order_item.request_return = True
            order_item.return_reason = reason_text(form.cleaned_data)
            order_item.save()
            messages.success(request, "Your return request has been submitted.")
            return redirect("view_status", orderItem_id)
        messages.error(request, " ".join(error for errors in form.errors.values() for error in errors))
    return redirect("view_status", orderItem_id)


@never_cache
@login_required(login_url="login")
def my_returns(request):
    items = (
        OrderItem.objects.filter(order__customer__user=request.user)
        .filter(Q(request_return=True) | Q(return_product=True) | Q(status="Returned") | Q(return_reject_reason__gt=""))
        .select_related("order", "product__product")
        .order_by("-id")
    )
    return render(request, "my_returns.html", {"items": items})


def process_item_return_and_refund(request, order_item_id):
    try:
        order_item = OrderItem.objects.get(id=order_item_id)
        if order_item.status == "Delivered":
            # Update to Returned
            order_item.status = "Returned"
            order_item.is_refunded = True  # Set refunded to True at the same time
            order_item.save()
            messages.success(request, "The item has been marked as returned and refunded.")
        else:
            messages.error(request, "The item is not eligible for return and refund.")
    except OrderItem.DoesNotExist:
        messages.error(request, "Order item not found.")
    return redirect('my_orders')
from django.shortcuts import get_object_or_404, redirect


from django.shortcuts import get_object_or_404, redirect
from .models import OrderItem

@require_POST
def refund_order(request, order_item_id):
    if not request.user.is_authenticated or not request.user.is_superuser:
        return redirect("admin_login")

    order_item = get_object_or_404(OrderItem, id=order_item_id)
    if not order_item.is_refunded:
        order_item.is_refunded = True
        order_item.save()
        # Optionally, handle wallet transactions or other logic here
    return redirect('admin_order', order_id=order_item.order.id)  # Pass the order_id here







from django.shortcuts import render


def search_products(request):
    # The shop page already shows search results, so send the visitor there.
    params = {}
    query = request.GET.get("query", "").strip()
    if query:
        params["search"] = query
    for name in ("category", "brand"):
        value = request.GET.get(name, "")
        if value.isdecimal():
            params[name] = value
    return redirect(f"{reverse('shop_page')}?{urlencode(params)}")


@login_required(login_url="login")
@require_POST
@transaction.atomic
def retry_payment(request):
    return _verify_and_complete_razorpay_payment(request)








#!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!! WISHLIST !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!

@login_required(login_url="login")
def wishlist_view(request):
    customer = Customer.objects.get(user=request.user.pk)
    wished_products = WishList.objects.filter(customer=customer)
    context = {"wished_products": wished_products}
    return render(request, "wishlist.html", context)


@login_required(login_url="login")
@require_POST
def wishlist_add(request, pro_id):
    customer = get_object_or_404(Customer, user=request.user)
    product = get_object_or_404(ProductColorImage, id=pro_id)

    if WishList.objects.filter(customer=customer, product=product).exists():
        messages.error(request, "Product already in wishlist")
        return redirect("product_detail", product_id=pro_id)

    wishlist_item, created = WishList.objects.get_or_create(
        customer=customer, product=product, size="S", qty=1
    )

    if created:
        messages.success(request, "Product added to wishlist.")
    else:
        messages.info(request, "Product already in wishlist.")

    return redirect("product_detail", product_id=pro_id)


@login_required(login_url="login")
@require_POST
def wishlist_del(request, pro_id):
    customer = get_object_or_404(Customer, user=request.user)
    WishList.objects.filter(id=pro_id, customer=customer).delete()
    messages.success(request, "Product removed from wishlist.")
    return redirect("wishlist_view")





















































#!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!

