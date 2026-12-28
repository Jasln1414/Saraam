from types import SimpleNamespace
from decimal import Decimal
import json
from unittest.mock import Mock, call, patch

from django.http import Http404, HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone

from cart_app import views as cart_views
from cart_app.models import CartItem, Customer, Order, OrderItem, WishList
from cart_app.views import (
    check_stock,
    delete_cart_items,
    payment_status,
    refund_order,
    request_cancel_order,
    request_return_product,
    retry_payment,
    update_total_price,
    view_order,
    view_status,
)


class RefundAuthorizationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def make_request(self, method, *, authenticated, superuser=False):
        request = getattr(self.factory, method.lower())("/admin/refund/12/")
        request.user = SimpleNamespace(
            is_authenticated=authenticated,
            is_superuser=superuser,
        )
        return request

    def test_anonymous_and_customer_cannot_access_refund(self):
        for authenticated, superuser in ((False, False), (True, False)):
            with (
                patch("cart_app.views.get_object_or_404") as get_order_item,
                patch("cart_app.views.redirect", return_value=HttpResponse(status=302)),
            ):
                response = refund_order(
                    self.make_request(
                        "POST",
                        authenticated=authenticated,
                        superuser=superuser,
                    ),
                    12,
                )

            self.assertEqual(response.status_code, 302)
            get_order_item.assert_not_called()

    def test_get_cannot_change_refund_state(self):
        with patch("cart_app.views.get_object_or_404") as get_order_item:
            response = refund_order(
                self.make_request("GET", authenticated=True, superuser=True),
                12,
            )

        self.assertEqual(response.status_code, 405)
        get_order_item.assert_not_called()

    def test_superuser_can_access_flag_only_refund_workflow(self):
        order_item = Mock(is_refunded=False)
        order_item.order.id = 42
        with (
            patch("cart_app.views.get_object_or_404", return_value=order_item),
            patch("cart_app.views.redirect", return_value=HttpResponse(status=302)) as redirect,
        ):
            response = refund_order(
                self.make_request("POST", authenticated=True, superuser=True),
                12,
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(order_item.is_refunded)
        order_item.save.assert_called_once_with()
        redirect.assert_called_once_with("admin_order", order_id=42)


class CustomerDataOwnershipTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(is_authenticated=True, pk=17, id=17)

    def make_request(self, method, path, *, data=None, user=None):
        request = getattr(self.factory, method.lower())(path, data=data or {})
        request.user = user or self.user
        request.session = {}
        return request

    def test_cart_item_delete_is_post_only(self):
        request = self.make_request("get", "/cart/delete/8/")
        with patch("cart_app.views.CartItem.objects.get") as get_cart_item:
            response = delete_cart_items(request, 8)

        self.assertEqual(response.status_code, 405)
        get_cart_item.assert_not_called()

    def test_customer_cannot_delete_another_users_cart_item(self):
        request = self.make_request("post", "/cart/delete/8/")
        with (
            patch(
                "cart_app.views.CartItem.objects.get",
                side_effect=CartItem.DoesNotExist,
            ) as get_cart_item,
            patch("cart_app.views.messages.error"),
            patch("cart_app.views.redirect", return_value=HttpResponse(status=302)),
        ):
            response = delete_cart_items(request, 8)

        self.assertEqual(response.status_code, 302)
        get_cart_item.assert_called_once_with(
            id=8,
            user_cart__customer__user=self.user,
        )

    def test_owner_can_delete_cart_item(self):
        request = self.make_request("post", "/cart/delete/8/")
        item = Mock()
        with (
            patch("cart_app.views.CartItem.objects.get", return_value=item) as get_cart_item,
            patch("cart_app.views.messages.success"),
            patch("cart_app.views.redirect", return_value=HttpResponse(status=302)),
        ):
            response = delete_cart_items(request, 8)

        self.assertEqual(response.status_code, 302)
        get_cart_item.assert_called_once_with(
            id=8,
            user_cart__customer__user=self.user,
        )
        item.delete.assert_called_once_with()

    def test_invalid_cart_quantity_is_rejected_before_lookup(self):
        for quantity in ("not-a-number", "0", "-2"):
            with self.subTest(quantity=quantity):
                request = self.make_request(
                    "post",
                    "/cart/update/",
                    data={"cart_item_id": "8", "new_quantity": quantity},
                )
                with patch("cart_app.views.CartItem.objects.get") as get_cart_item:
                    response = update_total_price(request)

                self.assertEqual(response.status_code, 400)
                get_cart_item.assert_not_called()

    def test_quantity_update_is_scoped_to_owner(self):
        request = self.make_request(
            "post",
            "/cart/update/",
            data={"cart_item_id": "8", "new_quantity": "2"},
        )
        with patch(
            "cart_app.views.CartItem.objects.get",
            side_effect=CartItem.DoesNotExist,
        ) as get_cart_item:
            response = update_total_price(request)

        self.assertEqual(response.status_code, 404)
        get_cart_item.assert_called_once_with(
            id="8",
            user_cart__customer__user=self.user,
        )

    def test_stock_lookup_is_scoped_to_owner(self):
        request = self.make_request("get", "/cart/check-stock/", data={"cart_item_id": "8"})
        with patch(
            "cart_app.views.CartItem.objects.get",
            side_effect=CartItem.DoesNotExist,
        ) as get_cart_item:
            response = check_stock(request)

        self.assertEqual(response.status_code, 404)
        get_cart_item.assert_called_once_with(
            id="8",
            user_cart__customer__user=self.user,
        )

    def test_wishlist_add_is_post_only(self):
        request = self.make_request("get", "/wishlist/add/8/")
        with patch("cart_app.views.get_object_or_404") as get_object:
            response = cart_views.wishlist_add(request, 8)

        self.assertEqual(response.status_code, 405)
        get_object.assert_not_called()

    def test_wishlist_delete_is_post_only(self):
        request = self.make_request("get", "/wishlist/delete/8/")
        with patch("cart_app.views.WishList.objects.filter") as filter_wishlist:
            response = cart_views.wishlist_del(request, 8)

        self.assertEqual(response.status_code, 405)
        filter_wishlist.assert_not_called()

    def test_wishlist_delete_is_scoped_to_current_customer(self):
        request = self.make_request("post", "/wishlist/delete/8/")
        customer = Mock()
        queryset = Mock()
        with (
            patch("cart_app.views.get_object_or_404", return_value=customer) as get_object,
            patch("cart_app.views.WishList.objects.filter", return_value=queryset) as filter_wishlist,
            patch("cart_app.views.messages.success"),
            patch("cart_app.views.redirect", return_value=HttpResponse(status=302)),
        ):
            response = cart_views.wishlist_del(request, 8)

        self.assertEqual(response.status_code, 302)
        get_object.assert_called_once_with(Customer, user=self.user)
        filter_wishlist.assert_called_once_with(id=8, customer=customer)
        queryset.delete.assert_called_once_with()

    def test_order_detail_lookup_is_scoped_to_owner(self):
        request = self.make_request("get", "/orders/8/")
        customer = Mock()
        with patch(
            "cart_app.views.get_object_or_404",
            side_effect=[customer, Http404],
        ) as get_object:
            with self.assertRaises(Http404):
                view_order(request, 8)

        self.assertEqual(
            get_object.call_args_list,
            [
                call(Customer, user=self.user),
                call(Order, pk=8, customer=customer),
            ],
        )

    def test_order_status_lookup_is_scoped_to_owner(self):
        request = self.make_request("get", "/orders/status/8/")
        with patch(
            "cart_app.views.get_object_or_404",
            side_effect=Http404,
        ) as get_object:
            with self.assertRaises(Http404):
                view_status(request, 8)

        get_object.assert_called_once_with(
            OrderItem,
            pk=8,
            order__customer__user=self.user,
        )

    def test_cancel_request_is_post_only(self):
        request = self.make_request("get", "/orders/cancel/8/")
        with patch("cart_app.views.get_object_or_404") as get_object:
            response = request_cancel_order(request, 8)

        self.assertEqual(response.status_code, 405)
        get_object.assert_not_called()

    def test_customer_cannot_cancel_another_users_order(self):
        request = self.make_request("post", "/orders/cancel/8/")
        with patch(
            "cart_app.views.get_object_or_404",
            side_effect=Http404,
        ) as get_object:
            with self.assertRaises(Http404):
                request_cancel_order(request, 8)

        get_object.assert_called_once_with(
            OrderItem,
            pk=8,
            order__customer__user=self.user,
        )

    def test_owner_can_request_cancellation_when_eligible(self):
        request = self.make_request("post", "/orders/cancel/8/")
        item = Mock(status="Order Placed", request_cancel=False, cancel=False)
        item.each_price = 12
        item.qty = 1
        with (
            patch("cart_app.views.get_object_or_404", return_value=item),
            patch("cart_app.views.render", return_value=HttpResponse(status=200)),
        ):
            response = request_cancel_order(request, 8)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(item.request_cancel)
        item.save.assert_called_once_with()

    def test_customer_cannot_request_return_for_another_users_order(self):
        request = self.make_request("get", "/orders/return/8/")
        with patch(
            "cart_app.views.get_object_or_404",
            side_effect=Http404,
        ) as get_object:
            with self.assertRaises(Http404):
                request_return_product(request, 8)

        get_object.assert_called_once_with(
            OrderItem,
            pk=8,
            order__customer__user=self.user,
        )

    def test_owner_can_submit_eligible_return_request(self):
        request = self.make_request("post", "/orders/return/8/", data={"reason": "Damaged"})
        item = Mock(
            status="Delivered",
            request_return=False,
            return_product=False,
            return_reject_reason=None,
            delivered_at=None,
            created_at=timezone.now(),
        )
        item.each_price = 12
        item.qty = 1
        form = Mock()
        form.is_valid.return_value = True
        form.cleaned_data = {"reason": "Damaged"}
        with (
            patch("cart_app.views.get_object_or_404", return_value=item),
            patch("cart_app.views.ReturnOrderForm", return_value=form),
            patch("cart_app.views.messages.success"),
            patch("cart_app.views.redirect", return_value=HttpResponse(status=302)),
        ):
            response = request_return_product(request, 8)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(item.request_return)
        self.assertEqual(item.return_reason, "Damaged")
        item.save.assert_called_once_with()

    def test_payment_status_is_scoped_to_order_owner(self):
        request = self.make_request("get", "/payments/status/8/")
        with patch(
            "cart_app.views.get_object_or_404",
            side_effect=Http404,
        ) as get_object:
            with self.assertRaises(Http404):
                payment_status(request, 8)

        get_object.assert_called_once_with(
            Order,
            payment_id=8,
            customer__user=self.user,
        )

    def test_retry_payment_is_post_only_and_owner_scoped(self):
        get_request = self.make_request("get", "/payments/retry/")
        with patch("cart_app.views.Order.objects.get") as get_order:
            get_response = retry_payment(get_request)

        self.assertEqual(get_response.status_code, 405)
        get_order.assert_not_called()

        post_request = self.make_request(
            "post",
            "/payments/retry/",
            data={
                "local_order_id": "8",
                "razorpay_payment_id": "test-id",
                "razorpay_order_id": "order_test",
                "razorpay_signature": "signature",
            },
        )
        retry_view = retry_payment.__wrapped__.__wrapped__.__wrapped__
        with patch(
            "cart_app.views._verify_and_complete_razorpay_payment",
            return_value=HttpResponse(status=200),
        ) as verify:
            post_response = retry_view(post_request)

        self.assertEqual(post_response.status_code, 200)
        verify.assert_called_once_with(post_request)


class RazorpayPaymentFlowTests(SimpleTestCase):
    def setUp(self):
        test_settings = override_settings(
            RAZORPAY_KEY_ID="test-key-id",
            RAZORPAY_KEY_SECRET="test-server-secret",
        )
        test_settings.enable()
        self.addCleanup(test_settings.disable)
        self.factory = RequestFactory()
        self.user = SimpleNamespace(is_authenticated=True, pk=17, id=17)
        self.order = SimpleNamespace(
            pk=42,
            payment_id=9,
            payment_transaction_id="order_test123",
            payment_method="Razorpay",
            total=199,
            tracking_id="TRACK12345",
            paid=False,
            coupon_applied=False,
            coupon_name=None,
            customer=SimpleNamespace(),
            status="Pending",
            save=Mock(),
        )
        self.payment = SimpleNamespace(
            amount=Decimal("199.00"),
            pending=True,
            failed=False,
            success=False,
            transaction_id=None,
            paid_at=None,
            save=Mock(),
        )
        self.provider_order = {
            "id": "order_test123",
            "amount": 19900,
            "currency": "INR",
            "receipt": "TRACK12345",
            "notes": {"local_order_id": "42"},
        }
        self.provider_payment = {
            "id": "pay_test123",
            "order_id": "order_test123",
            "amount": 19900,
            "currency": "INR",
            "status": "captured",
            "captured": True,
        }
        for provider_patch in (
            patch(
                "cart_app.views.razorpay_client.order.create",
                return_value={
                    "id": "order_test123",
                    "amount": 19900,
                    "currency": "INR",
                },
            ),
            patch(
                "cart_app.views.razorpay_client.order.fetch",
                return_value=self.provider_order,
            ),
            patch(
                "cart_app.views.razorpay_client.payment.fetch",
                return_value=self.provider_payment,
            ),
            patch("cart_app.views.razorpay_client.utility.verify_payment_signature"),
        ):
            provider_patch.start()
            self.addCleanup(provider_patch.stop)

    def make_callback(self, **overrides):
        data = {
            "local_order_id": "42",
            "razorpay_order_id": "order_test123",
            "razorpay_payment_id": "pay_test123",
            "razorpay_signature": "valid-signature",
            "payment_status": "success",
        }
        data.update(overrides)
        request = self.factory.post("/payments/success/", data)
        request.user = self.user
        request.session = {}
        return request

    def make_checkout_data(self):
        cart_item = SimpleNamespace(
            product_id=5,
            product_size="M",
            quantity=1,
            total_price=100,
            product=SimpleNamespace(product=SimpleNamespace(offer_price=100)),
        )
        address = SimpleNamespace(
            id=3,
            first_name="Test",
            last_name="Customer",
            email="test@example.invalid",
            phone_number="0000000000",
            house_name="Test",
            postal_code="00000",
            city="Test",
            state="Test",
            country="IN",
        )
        customer = SimpleNamespace(user=self.user)
        return customer, address, [cart_item]

    def test_template_configuration_exposes_only_the_public_key_id(self):
        with override_settings(
            RAZORPAY_KEY_ID="public-key-id",
            RAZORPAY_KEY_SECRET="server-only-placeholder",
        ):
            self.assertEqual(
                cart_views._public_razorpay_key_id(), "public-key-id"
            )
        with override_settings(
            RAZORPAY_KEY_ID="public-key-id",
            RAZORPAY_KEY_SECRET="",
        ):
            self.assertEqual(cart_views._public_razorpay_key_id(), "")

    def configure_callback(self, *, order=None, payment=None):
        order = order or self.order
        payment = payment or self.payment
        order_queryset = Mock()
        order_queryset.get.return_value = order
        payment_queryset = Mock()
        payment_queryset.get.return_value = payment
        mocks = (
            patch(
                "cart_app.views.Order.objects.select_for_update",
                return_value=order_queryset,
            ),
            patch(
                "cart_app.views.Payment.objects.select_for_update",
                return_value=payment_queryset,
            ),
            patch("cart_app.views.razorpay_client.utility.verify_payment_signature"),
            patch(
                "cart_app.views.razorpay_client.order.fetch",
                return_value=self.provider_order,
            ),
            patch(
                "cart_app.views.razorpay_client.payment.fetch",
                return_value=self.provider_payment,
            ),
        )
        return mocks, order_queryset

    def test_razorpay_is_no_longer_accepted_at_checkout(self):
        request = self.factory.post(
            "/place-order/",
            {"select_address": "3", "payment_method": "Razorpay"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        request.user = self.user
        request.session = {}
        with (
            patch("cart_app.views.messages"),
            patch("cart_app.views.Address.objects.filter") as addresses,
            patch("cart_app.views.Order.objects.create") as create_order,
            patch("cart_app.views.razorpay_client.order.create") as create_provider_order,
        ):
            response = cart_views.place_order.__wrapped__.__wrapped__.__wrapped__(
                request
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Please select a valid payment method.",
            json.loads(response.content)["message"],
        )
        addresses.assert_not_called()
        create_order.assert_not_called()
        create_provider_order.assert_not_called()

    def test_missing_razorpay_configuration_blocks_callback_verification(self):
        request = self.make_callback()
        with (
            override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET=""),
            patch("cart_app.views.Order.objects.select_for_update") as get_order,
            patch("cart_app.views.razorpay_client.utility.verify_payment_signature") as verify,
        ):
            response = cart_views._verify_and_complete_razorpay_payment(request)

        self.assertEqual(response.status_code, 503)
        self.assertIn(
            "Razorpay payments are currently unavailable",
            json.loads(response.content)["message"],
        )
        get_order.assert_not_called()
        verify.assert_not_called()

    def test_provider_order_creation_persists_a_pending_local_order(self):
        customer, address, cart_items = self.make_checkout_data()
        pending_orders = Mock()
        pending_orders.filter.return_value.order_by.return_value = []
        order_manager = Mock()
        order_manager.select_for_update.return_value = pending_orders
        new_order = SimpleNamespace(
            pk=42,
            tracking_id="TRACK12345",
            payment_transaction_id=None,
            save=Mock(),
        )
        payment = SimpleNamespace()
        with (
            patch(
                "cart_app.views.Order.objects.select_for_update",
                return_value=order_manager.select_for_update.return_value,
            ) as select_orders,
            patch("cart_app.views.Payment.objects.create", return_value=payment) as create_payment,
            patch("cart_app.views.Order.objects.create", return_value=new_order) as create_order,
            patch("cart_app.views.Shipping_address.objects.create") as create_shipping,
            patch("cart_app.views.OrderItem.objects.create") as create_item,
            patch("cart_app.views._razorpay_is_configured", return_value=True),
            patch(
                "cart_app.views.razorpay_client.order.create",
                return_value={
                    "id": "order_created",
                    "amount": 19900,
                    "currency": "INR",
                },
            ) as create_provider_order,
        ):
            result = cart_views._prepare_razorpay_order(
                customer, address, cart_items, 100, 99, 199, "TRACK12345",
                False, None, 0, 0,
            )

        self.assertEqual(result[:2], (new_order, "order_created"))
        create_payment.assert_called_once_with(
            method_name="Razorpay",
            amount=Decimal("199"),
            pending=True,
            failed=False,
            success=False,
        )
        self.assertFalse(create_order.call_args.kwargs["paid"])
        self.assertEqual(create_order.call_args.kwargs["status"], "Pending")
        self.assertEqual(create_order.call_args.kwargs["payment"], payment)
        create_shipping.assert_called_once()
        create_item.assert_called_once()
        create_provider_order.assert_called_once()
        self.assertEqual(
            create_provider_order.call_args.kwargs["data"]["notes"]["local_order_id"],
            "42",
        )
        new_order.save.assert_called_once_with(
            update_fields=["payment_transaction_id"]
        )
        select_orders.assert_called_once()

    def test_matching_pending_local_order_is_reused_on_retry(self):
        customer, address, cart_items = self.make_checkout_data()
        payment = SimpleNamespace(
            pending=False,
            failed=True,
            save=Mock(),
        )
        existing_order = SimpleNamespace(
            address_id=address.id,
            subtotal=100,
            shipping_charge=99,
            total=199,
            coupon_name=None,
            coupon_discount_percentage=0,
            discounted_price=0,
            payment_transaction_id="order_existing",
            payment=payment,
            status="Payment Failed",
            save=Mock(),
        )
        candidates = Mock()
        candidates.filter.return_value.order_by.return_value = [existing_order]
        order_manager = Mock()
        order_manager.select_for_update.return_value = candidates
        order_item_query = Mock()
        order_item_query.values_list.return_value = [(5, "M", 1, 100)]
        with (
            patch(
                "cart_app.views.Order.objects.select_for_update",
                return_value=order_manager.select_for_update.return_value,
            ),
            patch("cart_app.views.OrderItem.objects.filter", return_value=order_item_query),
            patch("cart_app.views.Payment.objects.create") as create_payment,
            patch("cart_app.views.Order.objects.create") as create_order,
            patch("cart_app.views.initiate_payment") as initiate,
        ):
            result = cart_views._prepare_razorpay_order(
                customer, address, cart_items, 100, 99, 199, "OTHERTRACK",
                False, None, 0, 0,
            )

        self.assertEqual(result, (existing_order, "order_existing", None))
        self.assertTrue(payment.pending)
        self.assertFalse(payment.failed)
        payment.save.assert_called_once_with(update_fields=["pending", "failed"])
        create_payment.assert_not_called()
        create_order.assert_not_called()
        initiate.assert_not_called()

    def test_invalid_signature_never_fetches_or_finalizes_payment(self):
        request = self.make_callback()
        mocks, _ = self.configure_callback()
        with (
            mocks[0],
            mocks[1],
            patch(
                "cart_app.views.razorpay_client.utility.verify_payment_signature",
                side_effect=cart_views.razorpay.errors.SignatureVerificationError,
            ),
            patch("cart_app.views.razorpay_client.order.fetch") as fetch_order,
            patch("cart_app.views.razorpay_client.payment.fetch") as fetch_payment,
            patch("cart_app.views._finalize_verified_payment") as finalize,
        ):
            response = cart_views._verify_and_complete_razorpay_payment(request)

        self.assertEqual(response.status_code, 400)
        fetch_order.assert_not_called()
        fetch_payment.assert_not_called()
        finalize.assert_not_called()

    def test_valid_signature_and_captured_payment_finalize_the_order(self):
        request = self.make_callback()
        mocks, _ = self.configure_callback()
        with (
            mocks[0],
            mocks[1],
            mocks[2] as verify,
            mocks[3],
            mocks[4],
            patch(
                "cart_app.views._finalize_verified_payment",
                return_value=True,
            ) as finalize,
        ):
            response = cart_views._verify_and_complete_razorpay_payment(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["status"], "success")
        verify.assert_called_once_with(
            {
                "razorpay_order_id": "order_test123",
                "razorpay_payment_id": "pay_test123",
                "razorpay_signature": "valid-signature",
            }
        )
        finalize.assert_called_once_with(
            request, self.order, self.payment, "pay_test123"
        )

    def test_wrong_local_provider_order_binding_is_rejected(self):
        request = self.make_callback(razorpay_order_id="order_other")
        mocks, _ = self.configure_callback()
        with mocks[0], mocks[1], patch(
            "cart_app.views.razorpay_client.utility.verify_payment_signature"
        ) as verify:
            response = cart_views._verify_and_complete_razorpay_payment(request)

        self.assertEqual(response.status_code, 400)
        verify.assert_not_called()

    def assert_provider_binding_mismatch_rejected(
        self, *, provider_order=None, provider_payment=None
    ):
        request = self.make_callback()
        mocks, _ = self.configure_callback()
        inventory = SimpleNamespace(quantity=5, save=Mock())
        cart_item = SimpleNamespace(
            pk=11, product_id=5, product_size="M", quantity=1, delete=Mock()
        )
        order_item = SimpleNamespace(
            product_id=5, size="M", qty=1, status="Pending", save=Mock()
        )
        order_items = Mock()
        order_items.filter.return_value = [order_item]
        cart_items = Mock()
        cart_items.filter.return_value = [cart_item]
        cart_delete_query = Mock()
        with (
            mocks[0],
            mocks[1],
            mocks[2],
            patch(
                "cart_app.views.razorpay_client.order.fetch",
                return_value=provider_order or self.provider_order,
            ),
            patch(
                "cart_app.views.razorpay_client.payment.fetch",
                return_value=provider_payment or self.provider_payment,
            ),
            patch(
                "cart_app.views.OrderItem.objects.select_for_update",
                return_value=order_items,
            ),
            patch(
                "cart_app.views.ProductSize.objects.select_for_update"
            ) as stock_lookup,
            patch(
                "cart_app.views.CartItem.objects.select_for_update",
                return_value=cart_items,
            ) as cart_lookup,
            patch(
                "cart_app.views.CartItem.objects.filter",
                return_value=cart_delete_query,
            ) as cart_delete,
            patch(
                "cart_app.views._finalize_verified_payment",
                wraps=cart_views._finalize_verified_payment,
            ) as finalize,
        ):
            stock_lookup.return_value.filter.return_value.first.return_value = inventory
            response = cart_views._verify_and_complete_razorpay_payment(request)

        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.order.paid)
        self.assertEqual(inventory.quantity, 5)
        inventory.save.assert_not_called()
        cart_item.delete.assert_not_called()
        stock_lookup.assert_not_called()
        cart_lookup.assert_not_called()
        cart_delete.assert_not_called()
        cart_delete_query.delete.assert_not_called()
        finalize.assert_not_called()

    def test_fetched_order_with_wrong_receipt_is_rejected_without_side_effects(self):
        wrong_order = dict(self.provider_order, receipt="OTHER-RECEIPT")
        self.assert_provider_binding_mismatch_rejected(
            provider_order=wrong_order
        )

    def test_fetched_order_with_wrong_local_order_notes_is_rejected(self):
        wrong_order = dict(
            self.provider_order,
            notes={"local_order_id": "another-local-order"},
        )
        self.assert_provider_binding_mismatch_rejected(
            provider_order=wrong_order
        )

    def test_fetched_order_with_wrong_resource_id_is_rejected(self):
        wrong_order = dict(self.provider_order, id="order_different")
        self.assert_provider_binding_mismatch_rejected(
            provider_order=wrong_order
        )

    def test_fetched_payment_with_wrong_resource_id_is_rejected(self):
        wrong_payment = dict(self.provider_payment, id="pay_different")
        self.assert_provider_binding_mismatch_rejected(
            provider_payment=wrong_payment
        )

    def test_wrong_provider_amount_or_currency_is_rejected(self):
        mismatches = (
            ("order", "amount", 19800),
            ("order", "currency", "USD"),
            ("payment", "amount", 19800),
            ("payment", "currency", "USD"),
        )
        for resource, field, value in mismatches:
            with self.subTest(resource=resource, field=field):
                request = self.make_callback()
                mocks, _ = self.configure_callback()
                wrong_order = dict(self.provider_order, **{field: value})
                wrong_payment = dict(self.provider_payment, **{field: value})
                with (
                    mocks[0],
                    mocks[1],
                    patch("cart_app.views.razorpay_client.utility.verify_payment_signature"),
                    patch(
                        "cart_app.views.razorpay_client.order.fetch",
                        return_value=(
                            wrong_order if resource == "order" else self.provider_order
                        ),
                    ),
                    patch(
                        "cart_app.views.razorpay_client.payment.fetch",
                        return_value=(
                            wrong_payment if resource == "payment" else self.provider_payment
                        ),
                    ),
                    patch("cart_app.views._finalize_verified_payment") as finalize,
                ):
                    response = cart_views._verify_and_complete_razorpay_payment(
                        request
                    )

                self.assertEqual(response.status_code, 400)
                finalize.assert_not_called()

    def test_pending_or_failed_provider_payment_is_not_marked_paid(self):
        for status, expected_status in (("authorized", 202), ("failed", 402)):
            with self.subTest(status=status):
                request = self.make_callback()
                mocks, _ = self.configure_callback()
                provider_payment = dict(
                    self.provider_payment,
                    status=status,
                    captured=status == "captured",
                )
                with (
                    mocks[0],
                    mocks[1],
                    patch("cart_app.views.razorpay_client.utility.verify_payment_signature"),
                    patch(
                        "cart_app.views.razorpay_client.order.fetch",
                        return_value=self.provider_order,
                    ),
                    patch(
                        "cart_app.views.razorpay_client.payment.fetch",
                        return_value=provider_payment,
                    ),
                    patch("cart_app.views._finalize_verified_payment") as finalize,
                ):
                    response = cart_views._verify_and_complete_razorpay_payment(
                        request
                    )

                self.assertEqual(response.status_code, expected_status)
                self.assertFalse(self.order.paid)
                finalize.assert_not_called()

    def test_duplicate_verified_callback_is_idempotent(self):
        request = self.make_callback()
        mocks, _ = self.configure_callback()

        def finalize_once(callback_request, order, payment, payment_id):
            order.paid = True
            payment.success = True
            payment.transaction_id = payment_id
            return True

        with (
            mocks[0],
            mocks[1],
            mocks[2] as verify,
            mocks[3],
            mocks[4],
            patch(
                "cart_app.views._finalize_verified_payment",
                side_effect=finalize_once,
            ) as finalize,
        ):
            first_response = cart_views._verify_and_complete_razorpay_payment(
                request
            )
            duplicate_response = cart_views._verify_and_complete_razorpay_payment(
                request
            )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(duplicate_response.status_code, 200)
        self.assertEqual(
            json.loads(duplicate_response.content)["duplicate"], True
        )
        self.assertEqual(verify.call_count, 2)
        finalize.assert_called_once()

    def test_owner_scoping_rejects_another_customers_local_order(self):
        request = self.make_callback()
        mocks, order_queryset = self.configure_callback()
        order_queryset.get.side_effect = Order.DoesNotExist
        with mocks[0], mocks[1]:
            response = cart_views._verify_and_complete_razorpay_payment(request)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            order_queryset.get.call_args.kwargs["customer__user"], self.user
        )

    def test_anonymous_user_cannot_access_payment_callbacks(self):
        request = self.factory.post("/payments/success/")
        request.user = SimpleNamespace(is_authenticated=False)
        with patch(
            "cart_app.views._verify_and_complete_razorpay_payment"
        ) as verify:
            success_response = cart_views.payment_success(request)
            retry_response = cart_views.retry_payment(request)

        self.assertEqual(success_response.status_code, 302)
        self.assertEqual(retry_response.status_code, 302)
        verify.assert_not_called()

    def test_completed_unpaid_state_is_not_retry_eligible(self):
        self.payment.pending = False
        self.payment.failed = False
        request = self.make_callback()
        mocks, _ = self.configure_callback()
        with (
            mocks[0],
            mocks[1],
            patch("cart_app.views.razorpay_client.utility.verify_payment_signature") as verify,
            patch("cart_app.views.razorpay_client.order.fetch") as fetch_order,
            patch("cart_app.views.razorpay_client.payment.fetch") as fetch_payment,
        ):
            response = cart_views._verify_and_complete_razorpay_payment(request)

        self.assertEqual(response.status_code, 409)
        verify.assert_not_called()
        fetch_order.assert_not_called()
        fetch_payment.assert_not_called()

    def test_verified_payment_updates_stock_only_after_capture(self):
        order_item = SimpleNamespace(
            product_id=5, size="M", qty=2, status="Pending", save=Mock()
        )
        product_size = SimpleNamespace(quantity=5, save=Mock())
        items_queryset = Mock()
        items_queryset.filter.return_value = [order_item]
        with (
            patch("cart_app.views.OrderItem.objects.select_for_update", return_value=items_queryset),
            patch(
                "cart_app.views.ProductSize.objects.select_for_update"
            ) as sizes,
            patch("cart_app.views._clear_cart_after_payment") as clear_cart,
        ):
            sizes.return_value.filter.return_value.first.return_value = product_size
            result = cart_views._finalize_verified_payment(
                SimpleNamespace(), self.order, self.payment, "pay_test123"
            )

        self.assertTrue(result)
        self.assertEqual(product_size.quantity, 3)
        self.assertTrue(self.order.paid)
        self.assertEqual(self.order.status, "Order Placed")
        clear_cart.assert_called_once()

    def test_insufficient_stock_keeps_paid_order_pending_for_review(self):
        order_item = SimpleNamespace(
            product_id=5, size="M", qty=2, status="Pending", save=Mock()
        )
        product_size = SimpleNamespace(quantity=1, save=Mock())
        items_queryset = Mock()
        items_queryset.filter.return_value = [order_item]
        with (
            patch("cart_app.views.OrderItem.objects.select_for_update", return_value=items_queryset),
            patch(
                "cart_app.views.ProductSize.objects.select_for_update"
            ) as sizes,
            patch("cart_app.views._clear_cart_after_payment") as clear_cart,
        ):
            sizes.return_value.filter.return_value.first.return_value = product_size
            result = cart_views._finalize_verified_payment(
                SimpleNamespace(), self.order, self.payment, "pay_test123"
            )

        self.assertFalse(result)
        self.assertTrue(self.order.paid)
        self.assertEqual(self.order.status, "Pending")
        self.assertEqual(product_size.quantity, 1)
        product_size.save.assert_not_called()
        clear_cart.assert_not_called()

    def test_cod_order_path_remains_available(self):
        request = self.factory.post(
            "/place-order/",
            {"select_address": "3", "payment_method": "COD"},
        )
        request.user = self.user
        request.session = {}
        cart_item = SimpleNamespace(
            product_id=5,
            product_size="M",
            quantity=1,
            total_price=100,
            product=SimpleNamespace(product=SimpleNamespace(offer_price=100)),
        )
        address = SimpleNamespace(
            id=3,
            first_name="Test",
            last_name="Customer",
            email="test@example.invalid",
            phone_number="0000000000",
            house_name="Test",
            postal_code="00000",
            city="Test",
            state="Test",
            country="IN",
        )
        cart_queryset = Mock()
        cart_queryset.filter.return_value.select_related.return_value = [cart_item]
        with (
            patch("cart_app.views.Address.objects.filter") as addresses,
            patch("cart_app.views.Customer.objects.select_for_update") as customers,
            patch("cart_app.views._close_open_stripe_orders", return_value=None),
            patch("cart_app.views.CartItem.objects.select_for_update", return_value=cart_queryset),
            patch("cart_app.views.ProductSize.objects.select_for_update") as sizes,
            patch("cart_app.views.generate_tracking_id", return_value="TRACK12345"),
            patch("cart_app.views.create_order") as create_order,
            patch("cart_app.views.handle_cart_and_coupon"),
            patch("cart_app.views.messages.success"),
            patch("cart_app.views.redirect", return_value=HttpResponse(status=302)),
        ):
            addresses.return_value.first.return_value = address
            customers.return_value.get.return_value = SimpleNamespace(user=self.user)
            sizes.return_value.filter.return_value.first.return_value = SimpleNamespace(
                quantity=4
            )
            response = cart_views.place_order.__wrapped__.__wrapped__.__wrapped__(
                request
            )

        self.assertEqual(response.status_code, 302)
        create_order.assert_called_once()

    def test_wallet_order_path_remains_available(self):
        request = self.factory.post(
            "/place-order/",
            {"select_address": "3", "payment_method": "wallet"},
        )
        request.user = self.user
        request.session = {}
        customer, address, cart = self.make_checkout_data()
        cart_queryset = Mock()
        cart_queryset.filter.return_value.select_related.return_value = cart
        wallet = SimpleNamespace(balance=1000, save=Mock())
        payment = Mock()
        with (
            patch("cart_app.views.Address.objects.filter") as addresses,
            patch("cart_app.views.Customer.objects.select_for_update") as customers,
            patch("cart_app.views._close_open_stripe_orders", return_value=None),
            patch("cart_app.views.CartItem.objects.select_for_update", return_value=cart_queryset),
            patch("cart_app.views.ProductSize.objects.select_for_update") as sizes,
            patch("cart_app.views.generate_tracking_id", return_value="TRACK12345"),
            patch("cart_app.views.Wallet.objects.get", return_value=wallet) as get_wallet,
            patch("cart_app.views.generate_unique_transaction_id", return_value="wallet_txn"),
            patch("cart_app.views.Payment.objects.create", return_value=payment) as create_payment,
            patch("cart_app.views.create_order") as create_order,
            patch("cart_app.views.handle_cart_and_coupon"),
            patch("cart_app.views.messages.success"),
            patch("cart_app.views.redirect", return_value=HttpResponse(status=302)),
        ):
            addresses.return_value.first.return_value = address
            customers.return_value.get.return_value = customer
            sizes.return_value.filter.return_value.first.return_value = SimpleNamespace(
                quantity=4
            )
            response = cart_views.place_order.__wrapped__.__wrapped__.__wrapped__(
                request
            )

        self.assertEqual(response.status_code, 302)
        get_wallet.assert_called_once_with(user=self.user)
        create_payment.assert_called_once()
        create_order.assert_called_once()
        self.assertEqual(wallet.balance, 801)


class StripePageLookTests(SimpleTestCase):
    def setUp(self):
        photo = SimpleNamespace(url="/media/dress.jpg")
        self.item = SimpleNamespace(
            product=SimpleNamespace(product=SimpleNamespace(name="Coral Dress"), image1=photo),
            product_size="M", quantity=2,
        )

    def start(self, popup):
        """Start a payment with a pretend Stripe, and return what was sent to it."""
        sessions = Mock()
        sessions.create.return_value = SimpleNamespace(id="cs_1", url="u", client_secret="s")
        order = Mock(pk=7)
        customer = SimpleNamespace(user=SimpleNamespace(email="a@example.com"))
        with (
            patch("cart_app.views._stripe_sessions", return_value=sessions),
            patch("cart_app.views.Payment.objects.create"),
            patch("cart_app.views.Order.objects.create", return_value=order),
            patch("cart_app.views.OrderItem.objects.create"),
            patch("cart_app.views._save_shipping_address"),
        ):
            _, cancel = cart_views._start_stripe_payment(
                RequestFactory().get("/"), customer, Mock(), [], "Stripe INR",
                500, 99, 599, "ABC", None, 0, popup=popup,
            )
        self.assertEqual(cancel, "/payment/stripe/cancel/7/")
        self.assertEqual(order.payment_transaction_id, "cs_1")
        return sessions.create.call_args.kwargs["params"]

    def test_popup_payment_stays_on_our_page(self):
        params = self.start(popup=True)
        self.assertEqual(params["ui_mode"], "elements")
        self.assertIn("/payment/stripe/success/", params["return_url"])
        self.assertEqual(params["line_items"][0]["price_data"]["unit_amount"], 59900)
        # Stripe refuses these together with the pop-up
        for name in ("success_url", "cancel_url", "branding_settings", "custom_text"):
            self.assertNotIn(name, params)

    def test_full_page_is_the_backup(self):
        params = self.start(popup=False)
        self.assertNotIn("ui_mode", params)
        self.assertEqual(params["branding_settings"]["display_name"], "SARAAM")
        self.assertIn("/payment/stripe/cancel/7/", params["cancel_url"])

    def line(self, items, **extra):
        return cart_views._stripe_order_line(RequestFactory().get("/", **extra), "ABC", items)

    def test_page_shows_what_is_in_the_order(self):
        line = self.line([self.item])
        self.assertEqual(line["name"], "SARAAM order ABC")
        self.assertEqual(line["description"], "Coral Dress (M) x 2")

    def test_long_orders_are_shortened(self):
        self.assertEqual(len(self.line([self.item] * 60)["description"]), 300)

    def test_photos_are_sent_only_from_the_https_shop(self):
        self.assertNotIn("images", self.line([self.item]))
        line = self.line([self.item] * 9, secure=True)
        self.assertEqual(line["images"], ["https://testserver/media/dress.jpg"] * 8)


@override_settings(USD_INR_RATE=Decimal("90"), STRIPE_WEBHOOK_SECRET="whsec_test")
class StripePaymentTests(SimpleTestCase):
    def setUp(self):
        self.order = SimpleNamespace(
            pk=7, paid=False, payment_id=8, payment_method="Stripe USD",
            payment_transaction_id="cs_test_1",
        )
        self.payment = SimpleNamespace(amount=Decimal("8.21"))

    def session(self, **changes):
        values = dict(
            id="cs_test_1", payment_status="paid", client_reference_id="7",
            currency="usd", amount_total=821, payment_intent="pi_1",
        )
        return SimpleNamespace(**{**values, **changes})

    def complete(self, session):
        with (
            patch("cart_app.views.Payment.objects.select_for_update") as payments,
            patch("cart_app.views._finalize_verified_payment", return_value=True) as finalize,
        ):
            payments.return_value.get.return_value = self.payment
            result = cart_views._complete_stripe_order(Mock(), self.order, session)
        return result, finalize

    def test_amounts_in_rupees_and_dollars(self):
        self.assertEqual(cart_views._stripe_charge_amount(739, "inr"), Decimal("739.00"))
        self.assertEqual(cart_views._stripe_charge_amount(739, "usd"), Decimal("8.21"))

    def test_confirmed_payment_completes_the_order(self):
        result, finalize = self.complete(self.session())
        self.assertEqual(result, "paid")
        finalize.assert_called_once()

    def test_unpaid_or_mismatched_payment_never_completes_the_order(self):
        for changes, expected in (
            ({"payment_status": "unpaid"}, "unpaid"),
            ({"amount_total": 1}, "mismatch"),
            ({"currency": "inr"}, "mismatch"),
            ({"client_reference_id": "99"}, "mismatch"),
        ):
            with self.subTest(changes=changes), patch("cart_app.views.logger.error"):
                result, finalize = self.complete(self.session(**changes))
                self.assertEqual(result, expected)
                finalize.assert_not_called()

    def test_repeated_notification_does_not_complete_twice(self):
        self.order.paid = True
        result, finalize = self.complete(self.session())
        self.assertEqual(result, "paid")
        finalize.assert_not_called()

    def test_webhook_rejects_a_bad_signature(self):
        request = RequestFactory().post(
            "/payment/stripe/webhook/", b"{}", content_type="application/json",
            HTTP_STRIPE_SIGNATURE="t=1,v1=bad",
        )
        with patch("cart_app.views._lock_stripe_order") as lock_order:
            response = cart_views.stripe_webhook(request)
        self.assertEqual(response.status_code, 400)
        lock_order.assert_not_called()

    def test_coupon_discount_is_rounded_to_whole_rupees(self):
        coupon = SimpleNamespace(discount_percentage=10)
        self.assertEqual(cart_views._coupon_discount(coupon, 640), 64)
        self.assertEqual(cart_views._coupon_discount(coupon, 645), 65)
