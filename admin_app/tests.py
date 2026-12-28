from datetime import date
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.http import HttpResponse
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.middleware.csrf import CsrfViewMiddleware, RejectRequest

from admin_app.admin import ProductAdminForm
from admin_app.forms import ProductCreateForm, ProductEditForm, ProductSKUForm
from admin_app.models import Brand, Category, Product, ProductColorImage
from admin_app.views import (
    photo_problem,
    add_product,
    admin_logout,
    block_user,
    edit_product,
    is_deleted,
    islisted,
    isunlisted,
    product_is_deleted,
    product_is_listed,
    product_is_unlisted,
    product_restore,
    restore,
    unblock_user,
    user_search,
)


class ProductAdminFormTests(SimpleTestCase):
    def is_valid_without_database(self, form):
        category_field = Product._meta.get_field("category")
        with patch.object(category_field, "validate"):
            return form.is_valid()

    def make_product(self, *, existing=True, sku=None):
        product = Product(
            name="Cotton Shirt",
            description="A suitable product description.",
            price=Decimal("10.00"),
            category=Category(pk=1, name="Apparel"),
            sku=sku,
        )
        if existing:
            product.pk = 42
            product._state.adding = False
        return product

    def make_form(self, *, sku="", product=None):
        product = product or self.make_product()
        data = {
            "name": "Cotton Shirt",
            "description": "A suitable product description.",
            "price": "10.00",
            "percentage": "5",
            "price_usd": "",
            "price_inr": "",
            "discount_percentage_usd": "0",
            "discount_percentage_inr": "0",
            "discount_start_date_usd": "",
            "discount_end_date_usd": "",
            "discount_start_date_inr": "",
            "discount_end_date_inr": "",
            "sku": sku,
            "category": "1",
            "brand": "",
            "type": "Shirt",
            "is_listed": "on",
            "is_deleted": "",
        }
        form = ProductAdminForm(data=data, instance=product)
        category_queryset = Mock()
        category_queryset.model = Category
        category_queryset.all.return_value = category_queryset
        category_queryset.get.return_value = product.category
        form.fields["category"].queryset = category_queryset
        return form

    @patch("admin_app.admin.Product.objects")
    @patch("admin_app.admin.Product.validate_constraints")
    def test_existing_product_with_null_sku_can_be_saved_without_sku(
        self, validate_constraints, products
    ):
        form = self.make_form(product=self.make_product(sku=None))

        self.assertFalse(form.fields["sku"].required)
        self.assertTrue(self.is_valid_without_database(form), form.errors)
        self.assertIsNone(form.cleaned_data["sku"])
        self.assertIsNone(form.save(commit=False).sku)
        products.filter.assert_not_called()

    @patch("admin_app.admin.Product.objects")
    @patch("admin_app.admin.Product.validate_constraints")
    def test_existing_product_can_receive_a_normalized_sku(
        self, validate_constraints, products
    ):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        form = self.make_form(
            sku="  new-shirt-001  ",
            product=self.make_product(sku=None),
        )

        self.assertTrue(self.is_valid_without_database(form), form.errors)
        self.assertEqual(form.cleaned_data["sku"], "NEW-SHIRT-001")
        self.assertEqual(form.save(commit=False).sku, "NEW-SHIRT-001")
        products.filter.assert_called_once_with(sku__iexact="NEW-SHIRT-001")

    @patch("admin_app.admin.Product.validate_constraints")
    def test_new_product_requires_an_sku(self, validate_constraints):
        form = self.make_form(
            sku="",
            product=self.make_product(existing=False),
        )

        self.assertTrue(form.fields["sku"].required)
        self.assertFalse(self.is_valid_without_database(form))
        self.assertIn("sku", form.errors)

    @patch("admin_app.admin.Product.objects")
    @patch("admin_app.admin.Product.validate_constraints")
    def test_duplicate_sku_is_rejected_without_regard_to_case(
        self, validate_constraints, products
    ):
        products.filter.return_value.exclude.return_value.exists.return_value = True
        form = self.make_form(
            sku="existing-shirt",
            product=self.make_product(sku=None),
        )

        self.assertFalse(self.is_valid_without_database(form))
        self.assertIn("already exists", str(form.errors["sku"]))
        products.filter.assert_called_once_with(sku__iexact="EXISTING-SHIRT")

    def test_product_admin_form_keeps_existing_model_fields_available(self):
        expected_fields = {
            field.name
            for field in Product._meta.fields
            if field.editable and field.name != "id"
        }

        self.assertEqual(set(ProductAdminForm.base_fields), expected_fields)


class ProductSKUFormTests(SimpleTestCase):
    @patch("admin_app.forms.Product.objects")
    def test_normalizes_new_sku(self, products):
        products.filter.return_value.exists.return_value = False

        form = ProductSKUForm({"sku": "  saram-123  "})

        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["sku"], "SARAM-123")
        products.filter.assert_called_once_with(sku__iexact="SARAM-123")

    @patch("admin_app.forms.Product.objects")
    def test_rejects_case_insensitive_duplicate_sku(self, products):
        products.filter.return_value.exists.return_value = True

        form = ProductSKUForm({"sku": "saram-123"})

        self.assertFalse(form.is_valid())
        self.assertIn("already exists", str(form.errors["sku"]))
        self.assertEqual(form["sku"].value(), "saram-123")

    def test_requires_sku_for_new_product(self):
        form = ProductSKUForm({"sku": "   "})

        self.assertFalse(form.is_valid())
        self.assertIn("Enter a product SKU", str(form.errors["sku"]))

    def test_blank_sku_is_allowed_for_existing_legacy_product(self):
        product = SimpleNamespace(pk=42, sku=None)
        form = ProductSKUForm({"sku": ""}, product=product, required=False)

        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["sku"])

    @patch("admin_app.forms.Product.objects")
    def test_existing_product_can_set_sku_without_matching_itself(self, products):
        product = SimpleNamespace(pk=42, sku=None)
        products.filter.return_value.exclude.return_value.exists.return_value = False

        form = ProductSKUForm(
            {"sku": " new-item "},
            product=product,
            required=False,
        )

        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["sku"], "NEW-ITEM")
        products.filter.assert_called_once_with(sku__iexact="NEW-ITEM")
        products.filter.return_value.exclude.assert_called_once_with(pk=42)


class ProductCreateFormTests(SimpleTestCase):
    category = SimpleNamespace(pk=1, id=1, name="Apparel")
    brand = SimpleNamespace(pk=9, name="Saram")

    def valid_data(self, **overrides):
        data = {
            "name": "Cotton Shirt",
            "category": "1",
            "type": "Shirt",
            "brand": "",
            "sku": "SHIRT-001",
            "price": "10.00",
            "percentage": "5",
            "exp_date": "",
            "description": "A suitable product description.",
            "price_usd": "",
            "price_inr": "",
            "discount_percentage_usd": "",
            "discount_percentage_inr": "",
            "discount_start_date_usd": "",
            "discount_end_date_usd": "",
            "discount_start_date_inr": "",
            "discount_end_date_inr": "",
        }
        data.update(overrides)
        return data

    def make_form(self, data):
        return ProductCreateForm(
            data,
            categories=[self.category],
            brands=[self.brand],
        )

    @patch("admin_app.forms.Product.objects")
    def test_valid_usd_only_product(self, products):
        products.filter.return_value.exists.return_value = False
        form = self.make_form(self.valid_data(price_usd="19.95"))

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["price_usd"], Decimal("19.95"))
        self.assertIsNone(form.cleaned_data["price_inr"])

    @patch("admin_app.forms.Product.objects")
    def test_valid_inr_only_product(self, products):
        products.filter.return_value.exists.return_value = False
        form = self.make_form(self.valid_data(price_inr="1599.00"))

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["price_usd"])
        self.assertEqual(form.cleaned_data["price_inr"], Decimal("1599.00"))

    @patch("admin_app.forms.Product.objects")
    def test_valid_product_with_both_currencies(self, products):
        products.filter.return_value.exists.return_value = False
        form = self.make_form(
            self.valid_data(price_usd="19.95", price_inr="1599.00")
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["price_usd"], Decimal("19.95"))
        self.assertEqual(form.cleaned_data["price_inr"], Decimal("1599.00"))

    def test_missing_sku_is_invalid(self):
        form = self.make_form(self.valid_data(sku=""))

        self.assertFalse(form.is_valid())
        self.assertIn("Enter a product SKU", str(form.errors["sku"]))

    @patch("admin_app.forms.Product.objects")
    def test_duplicate_sku_is_case_insensitive(self, products):
        products.filter.return_value.exists.return_value = True
        form = self.make_form(self.valid_data(sku="shirt-001"))

        self.assertFalse(form.is_valid())
        self.assertIn("already exists", str(form.errors["sku"]))
        products.filter.assert_called_once_with(sku__iexact="SHIRT-001")

    @patch("admin_app.forms.Product.objects")
    def test_negative_market_price_is_invalid(self, products):
        products.filter.return_value.exists.return_value = False
        form = self.make_form(self.valid_data(price_usd="-0.01"))

        self.assertFalse(form.is_valid())
        self.assertIn("price_usd", form.errors)

    @patch("admin_app.forms.Product.objects")
    def test_discount_above_one_hundred_is_invalid(self, products):
        products.filter.return_value.exists.return_value = False
        form = self.make_form(self.valid_data(discount_percentage_inr="100.01"))

        self.assertFalse(form.is_valid())
        self.assertIn("discount_percentage_inr", form.errors)

    @patch("admin_app.forms.Product.objects")
    def test_discount_dates_must_be_complete_and_ordered(self, products):
        products.filter.return_value.exists.return_value = False
        incomplete = self.make_form(
            self.valid_data(discount_start_date_usd="2026-01-01")
        )
        reversed_dates = self.make_form(
            self.valid_data(
                discount_start_date_inr="2026-02-01",
                discount_end_date_inr="2026-01-01",
            )
        )

        self.assertFalse(incomplete.is_valid())
        self.assertIn("discount_end_date_usd", incomplete.errors)
        self.assertFalse(reversed_dates.is_valid())
        self.assertIn("discount_end_date_inr", reversed_dates.errors)

    @patch("admin_app.views.Category.objects")
    @patch("admin_app.views.Brand.objects")
    @patch("admin_app.views.Product.objects")
    def test_invalid_submission_renders_all_submitted_values(
        self, products, brands, categories
    ):
        categories.filter.return_value.order_by.return_value = [self.category]
        brands.filter.return_value.order_by.return_value = [self.brand]
        products.filter.return_value.exists.return_value = False
        data = self.valid_data(
            name="Retained Shirt",
            brand="9",
            type="Retained Type",
            exp_date="2027-03-04",
            percentage="8",
            price_usd="-1.25",
            price_inr="31.75",
            discount_percentage_usd="27.50",
            discount_start_date_usd="2026-01-01",
            discount_percentage_inr="6.25",
        )
        request = RequestFactory().post("/admin/product/add/", data)
        request.user = SimpleNamespace(is_superuser=True, is_authenticated=False)

        response = add_product(request)

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        for submitted_value in (
            "Retained Shirt",
            "Retained Type",
            "SHIRT-001",
            "10.00",
            "2027-03-04",
            "31.75",
            "-1.25",
            "27.50",
            "2026-01-01",
            "6.25",
            "A suitable product description.",
        ):
            self.assertIn(submitted_value, content)
        self.assertIn('value="1" selected>Apparel', content)
        self.assertIn('value="9" selected', content)
        self.assertIn('name="percentage" placeholder="%"', content)
        self.assertIn('id="exampleInputPercentage" value="8"', content)
        self.assertFalse(products.create.called)

    @patch("admin_app.views.Category.objects")
    @patch("admin_app.views.Brand.objects")
    @patch("admin_app.views.Product.objects")
    @patch("admin_app.views.messages.success")
    def test_view_saves_independent_prices_as_decimals(
        self, success_message, products, brands, categories
    ):
        categories.filter.return_value.order_by.return_value = [self.category]
        brands.filter.return_value.order_by.return_value = [self.brand]
        products.filter.return_value.exists.return_value = False
        products.create.return_value = SimpleNamespace(pk=7)
        data = self.valid_data(
            brand="9",
            exp_date="2027-03-04",
            price_usd="19.95",
            price_inr="1599.00",
            discount_percentage_usd="12.50",
            discount_percentage_inr="20.00",
            discount_start_date_usd="2026-01-01",
            discount_end_date_usd="2026-01-31",
            discount_start_date_inr="2026-02-01",
            discount_end_date_inr="2026-02-28",
        )
        request = RequestFactory().post("/admin/product/add/", data)
        request.user = SimpleNamespace(is_superuser=True, is_authenticated=False)

        response = add_product(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(products.create.call_args.kwargs["price"], Decimal("10.00"))
        self.assertEqual(
            products.create.call_args.kwargs["price_usd"], Decimal("19.95")
        )
        self.assertEqual(
            products.create.call_args.kwargs["price_inr"], Decimal("1599.00")
        )
        self.assertEqual(products.create.call_args.kwargs["percentage"], 5)
        self.assertEqual(
            products.create.call_args.kwargs["discount_start_date_usd"].isoformat(),
            "2026-01-01",
        )
        self.assertEqual(
            products.create.call_args.kwargs["discount_end_date_inr"].isoformat(),
            "2026-02-28",
        )


class ProductEditFormTests(SimpleTestCase):
    category = SimpleNamespace(pk=1, id=1, name="Apparel")
    brand = SimpleNamespace(pk=9, id=9, name="Saram")

    def make_product(self, **overrides):
        values = {
            "pk": 42,
            "name": "Cotton Shirt",
            "category_id": 1,
            "category": self.category,
            "type": "Shirt",
            "brand_id": 9,
            "brand": self.brand,
            "sku": "EDIT-001",
            "price": Decimal("10.00"),
            "percentage": 5,
            "per_expiry_date": None,
            "description": "A suitable product description.",
            "price_usd": None,
            "price_inr": None,
            "discount_percentage_usd": Decimal("0"),
            "discount_percentage_inr": Decimal("0"),
            "discount_start_date_usd": None,
            "discount_end_date_usd": None,
            "discount_start_date_inr": None,
            "discount_end_date_inr": None,
            "save": Mock(),
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def make_form(self, data=None, product=None):
        return ProductEditForm(
            data,
            product=product or self.make_product(),
            categories=[self.category],
            brands=[self.brand],
        )

    @patch("admin_app.forms.Product.objects")
    def test_valid_usd_only_edit(self, products):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        form = self.make_form({"price_usd": "19.95"})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["price_usd"], Decimal("19.95"))
        self.assertIsNone(form.cleaned_data["price_inr"])

    @patch("admin_app.forms.Product.objects")
    def test_valid_inr_only_edit(self, products):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        form = self.make_form({"price_inr": "1599.00"})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["price_usd"])
        self.assertEqual(form.cleaned_data["price_inr"], Decimal("1599.00"))

    @patch("admin_app.forms.Product.objects")
    def test_valid_both_currency_edit(self, products):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        form = self.make_form(
            {"price_usd": "19.95", "price_inr": "1599.00"}
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["price_usd"], Decimal("19.95"))
        self.assertEqual(form.cleaned_data["price_inr"], Decimal("1599.00"))

    @patch("admin_app.forms.Product.objects")
    def test_rejects_negative_currency_prices(self, products):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        for field in ("price_usd", "price_inr"):
            with self.subTest(field=field):
                form = self.make_form({field: "-0.01"})
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    @patch("admin_app.forms.Product.objects")
    def test_rejects_currency_discounts_outside_range(self, products):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        for field in ("discount_percentage_usd", "discount_percentage_inr"):
            with self.subTest(field=field):
                form = self.make_form({field: "100.01"})
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    @patch("admin_app.forms.Product.objects")
    def test_rejects_incomplete_and_reversed_currency_discount_dates(self, products):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        incomplete = self.make_form(
            {"discount_start_date_usd": "2026-01-01"}
        )
        reversed_dates = self.make_form(
            {
                "discount_start_date_inr": "2026-02-01",
                "discount_end_date_inr": "2026-01-01",
            }
        )

        self.assertFalse(incomplete.is_valid())
        self.assertIn("discount_end_date_usd", incomplete.errors)
        self.assertFalse(reversed_dates.is_valid())
        self.assertIn("discount_end_date_inr", reversed_dates.errors)

    def test_existing_null_sku_does_not_block_editing(self):
        product = self.make_product(sku=None)
        form = self.make_form({}, product=product)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["sku"])

    @patch("admin_app.forms.Product.objects")
    def test_omitted_values_default_to_existing_product_values(self, products):
        products.filter.return_value.exclude.return_value.exists.return_value = False
        product = self.make_product(
            price_usd=Decimal("25.75"),
            discount_percentage_usd=Decimal("12.50"),
            discount_start_date_usd=date(2027, 1, 1),
            discount_end_date_usd=date(2027, 1, 31),
        )
        form = self.make_form({"name": "Updated Shirt"}, product)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["price_usd"], Decimal("25.75"))
        self.assertEqual(
            form.cleaned_data["discount_percentage_usd"], Decimal("12.50")
        )
        self.assertEqual(form.cleaned_data["discount_start_date_usd"], date(2027, 1, 1))

    @patch("admin_app.views.ProductColorImage.objects")
    @patch("admin_app.views.ProductSize.objects")
    @patch("admin_app.views.Brand.objects")
    def test_invalid_price_preserves_edit_fields_and_sizes(
        self, brands, sizes, color_images
    ):
        product = self.make_product(sku=None)
        color_image = SimpleNamespace(
            pk=11,
            product=product,
            image1=None,
            image2=None,
            image3=None,
            image4=None,
            save=Mock(),
        )
        size = SimpleNamespace(size="M", quantity=4, id=3, save=Mock())
        color_images.get.return_value = color_image
        sizes.filter.return_value = [size]
        brands.filter.return_value.order_by.return_value = [self.brand]
        data = {
            "name": "Retained Shirt",
            "category": "1",
            "type": "Retained Type",
            "brand": "9",
            "sku": "",
            "price": "12.50",
            "percentage": "7",
            "exp_date": "2027-03-04",
            "description": "Retained product description.",
            "price_usd": "-1.25",
            "price_inr": "31.75",
            "discount_percentage_usd": "27.50",
            "discount_percentage_inr": "6.25",
            "discount_start_date_usd": "2026-01-01",
            "discount_end_date_usd": "2026-01-31",
            "discount_start_date_inr": "",
            "discount_end_date_inr": "",
            "M": "8",
        }
        request = RequestFactory().post("/admin/product/edit/11/", data)
        request.user = User(pk=1, is_superuser=True)
        with (
            patch("accounts.context_processor.CartItem.objects.filter") as cart_filter,
            patch("accounts.context_processor.WishList.objects.filter") as wishlist_filter,
        ):
            cart_filter.return_value.count.return_value = 0
            wishlist_filter.return_value.count.return_value = 0
            response = edit_product(request, 11)

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        for submitted_value in (
            "Retained Shirt",
            "Retained Type",
            "12.50",
            "2027-03-04",
            "Retained product description.",
            "-1.25",
            "31.75",
            "27.50",
            "6.25",
            "2026-01-01",
            "value=\"8\"",
        ):
            self.assertIn(submitted_value, content)
        self.assertIn('value="1" selected', content)
        self.assertIn('value="9" selected', content)
        self.assertFalse(product.save.called)
        self.assertFalse(color_image.save.called)
        self.assertFalse(size.save.called)

    @patch("admin_app.views.ProductColorImage.objects")
    @patch("admin_app.views.ProductSize.objects")
    @patch("admin_app.views.Brand.objects")
    @patch("admin_app.views.messages.success")
    @patch("admin_app.views.transaction.atomic")
    def test_view_saves_currency_fields_without_converting_legacy_fields(
        self, atomic, success_message, brands, sizes, color_images
    ):
        product = self.make_product(sku=None)
        color_image = SimpleNamespace(
            pk=11,
            product=product,
            image1=None,
            image2=None,
            image3=None,
            image4=None,
            save=Mock(),
        )
        color_images.get.return_value = color_image
        sizes.filter.return_value = []
        brands.filter.return_value.order_by.return_value = [self.brand]
        data = {
            "name": "Updated Shirt",
            "category": "1",
            "type": "Shirt",
            "brand": "9",
            "sku": "",
            "price": "12.50",
            "percentage": "7",
            "exp_date": "",
            "description": "Updated product description.",
            "price_usd": "19.95",
            "price_inr": "1599.00",
            "discount_percentage_usd": "12.50",
            "discount_percentage_inr": "20.00",
            "discount_start_date_usd": "2027-01-01",
            "discount_end_date_usd": "2027-01-31",
            "discount_start_date_inr": "2027-02-01",
            "discount_end_date_inr": "2027-02-28",
        }
        request = RequestFactory().post("/admin/product/edit/11/", data)
        request.user = User(pk=1, is_superuser=True)
        with (
            patch("accounts.context_processor.CartItem.objects.filter") as cart_filter,
            patch("accounts.context_processor.WishList.objects.filter") as wishlist_filter,
        ):
            cart_filter.return_value.count.return_value = 0
            wishlist_filter.return_value.count.return_value = 0
            response = edit_product(request, 11)

        self.assertEqual(response.status_code, 302)
        self.assertIsNone(product.sku)
        self.assertEqual(product.price, Decimal("12.50"))
        self.assertEqual(product.percentage, 7)
        self.assertEqual(product.price_usd, Decimal("19.95"))
        self.assertEqual(product.price_inr, Decimal("1599.00"))
        self.assertEqual(product.discount_percentage_usd, Decimal("12.50"))
        self.assertEqual(product.discount_percentage_inr, Decimal("20.00"))
        self.assertEqual(product.discount_start_date_usd, date(2027, 1, 1))
        product.save.assert_called_once_with()


class ProductEditSafetyTests(SimpleTestCase):
    category = SimpleNamespace(pk=1, name="Apparel")
    brand = SimpleNamespace(pk=9, name="Saram")

    def setUp(self):
        self.product = SimpleNamespace(
            pk=42,
            name="Cotton Shirt",
            category_id=1,
            category=self.category,
            type="Shirt",
            brand_id=9,
            brand=self.brand,
            sku=None,
            price=Decimal("10.00"),
            percentage=5,
            per_expiry_date=None,
            description="A suitable product description.",
            price_usd=Decimal("20.00"),
            price_inr=Decimal("1500.00"),
            discount_percentage_usd=Decimal("10.00"),
            discount_percentage_inr=Decimal("15.00"),
            discount_start_date_usd=None,
            discount_end_date_usd=None,
            discount_start_date_inr=None,
            discount_end_date_inr=None,
            save=Mock(),
        )
        self.images = [
            SimpleNamespace(url=f"/media/existing-{index}.jpg", name=f"existing-{index}.jpg")
            for index in range(1, 5)
        ]
        self.color_image = SimpleNamespace(
            pk=11,
            product=self.product,
            image1=self.images[0],
            image2=self.images[1],
            image3=self.images[2],
            image4=self.images[3],
            save=Mock(),
        )
        self.sizes = [
            SimpleNamespace(size="S", quantity=2, save=Mock()),
            SimpleNamespace(size="M", quantity=4, save=Mock()),
        ]

    def edit(self, data=None, files=None, image_save_error=None):
        post_data = dict(data or {})
        post_data.update(files or {})
        atomic_context = MagicMock()
        atomic_context.__exit__.return_value = False

        with (
            patch("admin_app.views.ProductColorImage.objects") as color_images,
            patch("admin_app.views.ProductSize.objects") as sizes,
            patch("admin_app.views.Brand.objects") as brands,
            patch("admin_app.views.transaction.atomic") as atomic,
            patch("admin_app.views.photo_problem", return_value=""),
            patch("admin_app.views.messages.success") as success_message,
            patch("admin_app.views.messages.error") as error_message,
        ):
            color_images.get.return_value = self.color_image
            sizes.filter.return_value = self.sizes
            brands.filter.return_value.order_by.return_value = [self.brand]
            atomic.return_value = atomic_context
            if image_save_error:
                self.color_image.save.side_effect = image_save_error

            request = RequestFactory().post(
                "/admin/product/edit/11/",
                post_data,
            )
            request.user = User(pk=1, is_superuser=True)
            with (
                patch("accounts.context_processor.CartItem.objects.filter") as cart_filter,
                patch("accounts.context_processor.WishList.objects.filter") as wishlist_filter,
            ):
                cart_filter.return_value.count.return_value = 0
                wishlist_filter.return_value.count.return_value = 0
                response = edit_product(request, 11)

        return (
            response,
            atomic,
            atomic_context,
            success_message,
            error_message,
        )

    def test_valid_quantity_updates_keep_currency_and_legacy_fields_independent(self):
        response, atomic, _, _, _ = self.edit(
            {
                "S": "7",
                "price": "12.50",
                "percentage": "8",
                "price_usd": "21.25",
                "price_inr": "1750.00",
                "discount_percentage_usd": "12.50",
                "discount_percentage_inr": "20.00",
            }
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.sizes[0].quantity, 7)
        self.assertEqual(self.sizes[1].quantity, 4)
        self.sizes[0].save.assert_called_once_with()
        self.sizes[1].save.assert_not_called()
        self.assertEqual(self.product.price, Decimal("12.50"))
        self.assertEqual(self.product.percentage, 8)
        self.assertEqual(self.product.price_usd, Decimal("21.25"))
        self.assertEqual(self.product.price_inr, Decimal("1750.00"))
        self.assertEqual(
            self.product.discount_percentage_usd, Decimal("12.50")
        )
        self.assertEqual(
            self.product.discount_percentage_inr, Decimal("20.00")
        )
        atomic.assert_called_once_with()

    def test_negative_quantity_is_rejected(self):
        response, atomic, _, _, _ = self.edit({"S": "-1"})

        self.assertEqual(response.status_code, 200)
        self.assertIn("non-negative integer", response.content.decode())
        self.product.save.assert_not_called()
        self.color_image.save.assert_not_called()
        self.sizes[0].save.assert_not_called()
        atomic.assert_not_called()

    def test_non_integer_quantity_is_rejected(self):
        response, atomic, _, _, _ = self.edit({"S": "1.5"})

        self.assertEqual(response.status_code, 200)
        self.assertIn("non-negative integer", response.content.decode())
        self.product.save.assert_not_called()
        self.color_image.save.assert_not_called()
        atomic.assert_not_called()

    def test_missing_quantities_and_images_are_preserved(self):
        original_images = tuple(
            getattr(self.color_image, f"image{index}") for index in range(1, 5)
        )
        response, _, _, _, _ = self.edit({"name": "Updated Shirt"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual([size.quantity for size in self.sizes], [2, 4])
        for size in self.sizes:
            size.save.assert_not_called()
        self.assertEqual(
            tuple(
                getattr(self.color_image, f"image{index}")
                for index in range(1, 5)
            ),
            original_images,
        )
        self.product.save.assert_called_once_with()
        self.color_image.save.assert_called_once_with()

    def test_one_invalid_quantity_prevents_all_updates(self):
        response, atomic, _, _, _ = self.edit(
            {"name": "Must Not Save", "S": "8", "M": "invalid"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("non-negative integer", response.content.decode())
        self.product.save.assert_not_called()
        self.color_image.save.assert_not_called()
        for size in self.sizes:
            size.save.assert_not_called()
        atomic.assert_not_called()

    def test_image_database_failure_exits_atomic_and_shows_safe_error(self):
        uploaded_image = SimpleUploadedFile(
            "replacement.jpg",
            b"test image contents",
            content_type="image/jpeg",
        )
        response, atomic, atomic_context, success_message, _ = self.edit(
            {"name": "Changed Product", "S": "9"},
            files={"image1": uploaded_image},
            image_save_error=DatabaseError("internal database detail"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("No changes were applied", response.content.decode())
        self.assertNotIn("internal database detail", response.content.decode())
        self.product.save.assert_called_once_with()
        self.color_image.save.assert_called_once_with()
        self.assertEqual(self.product.name, "Cotton Shirt")
        self.assertIs(self.color_image.image1, self.images[0])
        self.sizes[0].save.assert_not_called()
        success_message.assert_not_called()
        atomic.assert_called_once_with()
        self.assertIs(
            atomic_context.__exit__.call_args.args[0],
            DatabaseError,
        )

    def test_missing_or_invalid_color_image_id_redirects_safely(self):
        with (
            patch("admin_app.views.ProductColorImage.objects") as color_images,
            patch("admin_app.views.messages.error"),
        ):
            color_images.get.side_effect = ProductColorImage.DoesNotExist
            request = RequestFactory().get("/admin/product/edit/999/")
            request.user = SimpleNamespace(
                is_authenticated=True,
                is_superuser=True,
                pk=1,
            )
            missing_response = edit_product(request, 999)

            invalid_response = edit_product(request, "not-an-integer")

        self.assertEqual(missing_response.status_code, 302)
        self.assertEqual(invalid_response.status_code, 302)
        color_images.get.assert_called_once_with(id=999)


class AdminOperationAuthorizationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def make_request(self, method, path, *, authenticated, superuser=False, pk=10):
        request = getattr(self.factory, method.lower())(path)
        request.user = SimpleNamespace(
            is_authenticated=authenticated,
            is_superuser=superuser,
            pk=pk,
        )
        return request

    def test_anonymous_and_customer_cannot_edit_product(self):
        for authenticated, superuser in ((False, False), (True, False)):
            with (
                patch("admin_app.views.messages.error"),
                patch("admin_app.views.ProductColorImage.objects.get") as get_product,
            ):
                response = edit_product(
                    self.make_request(
                        "POST",
                        "/admin/edit_product/7/",
                        authenticated=authenticated,
                        superuser=superuser,
                    ),
                    7,
                )

            self.assertEqual(response.status_code, 302)
            get_product.assert_not_called()

    def test_superuser_can_access_product_edit_form(self):
        category = SimpleNamespace(pk=2)
        product = SimpleNamespace(category=category, brand_id=None)
        color_image = SimpleNamespace(pk=7, product=product)
        with (
            patch(
                "admin_app.views.ProductColorImage.objects.get",
                return_value=color_image,
            ),
            patch("admin_app.views.ProductSize.objects.filter", return_value=[]),
            patch("admin_app.views.Brand.objects") as brands,
            patch("admin_app.views.ProductEditForm") as product_form,
            patch("admin_app.views.render", return_value=HttpResponse("edit form")),
        ):
            brands.filter.return_value.order_by.return_value = []
            response = edit_product(
                self.make_request(
                    "GET",
                    "/admin/edit_product/7/",
                    authenticated=True,
                    superuser=True,
                ),
                7,
            )

        self.assertEqual(response.status_code, 200)
        product_form.assert_called_once_with(
            None,
            product=product,
            categories=[category],
            brands=[],
        )

    def test_anonymous_and_customer_cannot_block_or_unblock(self):
        for action in (block_user, unblock_user):
            for authenticated, superuser in ((False, False), (True, False)):
                with (
                    patch("admin_app.views.messages.error"),
                    patch("admin_app.views.User.objects.get") as get_user,
                ):
                    response = action(
                        self.make_request(
                            "POST",
                            "/admin/user/4/",
                            authenticated=authenticated,
                            superuser=superuser,
                        ),
                        4,
                    )

                self.assertEqual(response.status_code, 302)
                get_user.assert_not_called()

    def test_get_cannot_block_or_unblock(self):
        for action in (block_user, unblock_user):
            with patch("admin_app.views.User.objects.get") as get_user:
                response = action(
                    self.make_request(
                        "GET",
                        "/admin/user/4/",
                        authenticated=True,
                        superuser=True,
                    ),
                    4,
                )

            self.assertEqual(response.status_code, 405)
            get_user.assert_not_called()

    def test_superuser_can_block_and_unblock_users(self):
        target = Mock(pk=20, username="customer", is_active=True)
        with (
            patch("admin_app.views.User.objects.get", return_value=target),
            patch("admin_app.views.messages.success"),
        ):
            blocked = block_user(
                self.make_request(
                    "POST",
                    "/admin/user/20/",
                    authenticated=True,
                    superuser=True,
                    pk=1,
                ),
                20,
            )
            self.assertFalse(target.is_active)

            unblocked = unblock_user(
                self.make_request(
                    "POST",
                    "/admin/user/20/",
                    authenticated=True,
                    superuser=True,
                    pk=1,
                ),
                20,
            )

        self.assertEqual(blocked.status_code, 302)
        self.assertEqual(unblocked.status_code, 302)
        self.assertTrue(target.is_active)
        self.assertEqual(target.save.call_count, 2)

    def test_administrator_cannot_block_their_own_account(self):
        administrator = Mock(pk=1, username="admin", is_active=True)
        with (
            patch("admin_app.views.User.objects.get", return_value=administrator),
            patch("admin_app.views.messages.error"),
        ):
            response = block_user(
                self.make_request(
                    "POST",
                    "/admin/user/1/",
                    authenticated=True,
                    superuser=True,
                    pk=1,
                ),
                1,
            )

        self.assertEqual(response.status_code, 302)
        administrator.save.assert_not_called()


class AdminStateMutationAuthorizationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def make_request(self, method, *, authenticated, superuser):
        request = getattr(self.factory, method.lower())("/admin/mutation/")
        request.user = SimpleNamespace(
            is_authenticated=authenticated,
            is_superuser=superuser,
        )
        return request

    def test_anonymous_and_customers_cannot_mutate_category_or_product(self):
        actions = (
            (islisted, "Category"),
            (isunlisted, "Category"),
            (is_deleted, "Category"),
            (restore, "Category"),
            (product_is_deleted, "Product"),
            (product_restore, "Product"),
            (product_is_listed, "Product"),
            (product_is_unlisted, "Product"),
        )
        for action, _ in actions:
            for authenticated, superuser in ((False, False), (True, False)):
                with patch("admin_app.views.messages.error"):
                    response = action(
                        self.make_request(
                            "POST",
                            authenticated=authenticated,
                            superuser=superuser,
                        ),
                        1,
                    )
                self.assertEqual(response.status_code, 302)

    def test_get_requests_cannot_mutate_category_or_product(self):
        actions = (
            (islisted, "admin_app.views.Category.objects.get"),
            (isunlisted, "admin_app.views.Category.objects.get"),
            (is_deleted, "admin_app.views.Category.objects.get"),
            (restore, "admin_app.views.Category.objects.get"),
            (product_is_deleted, "admin_app.views.ProductColorImage.objects.get"),
            (product_restore, "admin_app.views.ProductColorImage.objects.get"),
            (product_is_listed, "admin_app.views.ProductColorImage.objects.get"),
            (product_is_unlisted, "admin_app.views.ProductColorImage.objects.get"),
        )
        for action, lookup in actions:
            with patch(lookup) as get_object:
                response = action(
                    self.make_request(
                        "GET",
                        authenticated=True,
                        superuser=True,
                    ),
                    1,
                )
            self.assertEqual(response.status_code, 405)
            get_object.assert_not_called()

    def test_superuser_can_mutate_category_state(self):
        category = Mock(is_listed=False, is_deleted=False)
        with (
            patch(
                "admin_app.views.Category.objects.get",
                return_value=category,
            ),
            patch("admin_app.views.Product.objects.filter") as filter_products,
        ):
            filter_products.return_value.update.return_value = 1
            response = islisted(
                self.make_request(
                    "POST",
                    authenticated=True,
                    superuser=True,
                ),
                1,
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(category.is_listed)
        category.save.assert_called_once_with()

    def test_user_search_requires_superuser_and_post(self):
        anonymous = self.make_request(
            "POST",
            authenticated=False,
            superuser=False,
        )
        customer = self.make_request(
            "POST",
            authenticated=True,
            superuser=False,
        )
        with patch("admin_app.views.messages.error"):
            self.assertEqual(user_search(anonymous).status_code, 302)
            self.assertEqual(user_search(customer).status_code, 302)

        get_request = self.make_request(
            "GET",
            authenticated=True,
            superuser=True,
        )
        with patch("admin_app.views.User.objects.filter") as filter_users:
            response = user_search(get_request)
        self.assertEqual(response.status_code, 405)
        filter_users.assert_not_called()


class AdminCSRFTests(TestCase):
    def test_post_without_valid_csrf_is_rejected(self):
        request = RequestFactory().post(
            "/admin/islisted/1",
            data={},
        )
        request.user = SimpleNamespace(
            is_authenticated=True,
            is_superuser=True,
        )
        middleware = CsrfViewMiddleware(lambda req: HttpResponse(status=302))
        with self.assertRaises(RejectRequest):
            middleware._check_token(request)


class PhotoUploadTests(TestCase):
    def photo(self, name="dress.jpg", size=(400, 500), kind="JPEG"):
        data = BytesIO()
        Image.new("RGB", size, "pink").save(data, kind)
        return SimpleUploadedFile(name, data.getvalue(), content_type="image/jpeg")

    def test_good_photos_are_accepted_and_can_be_saved_afterwards(self):
        for name, kind in (("a.jpg", "JPEG"), ("a.JPEG", "JPEG"), ("a.png", "PNG"), ("a.webp", "WEBP")):
            photo = self.photo(name, kind=kind)
            self.assertEqual(photo_problem(photo), "", name)
            self.assertEqual(photo.tell(), 0)

    def test_bad_photos_are_refused_with_the_reason(self):
        whole = self.photo().read()
        noise = Image.effect_noise((600, 600), 90)
        data = BytesIO()
        noise.save(data, "JPEG")
        cases = (
            (SimpleUploadedFile("notes.pdf", b"%PDF-1.4"), "JPG, PNG or WEBP"),
            (SimpleUploadedFile("page.html", whole), "JPG, PNG or WEBP"),
            (SimpleUploadedFile("fake.jpg", b"only text"), "damaged"),
            (SimpleUploadedFile("half.jpg", data.getvalue()[: len(data.getvalue()) // 2]), "damaged"),
            (self.photo("old.jpg", kind="GIF"), "damaged"),
            (SimpleUploadedFile("big.jpg", whole + b"0" * (5 * 1024 * 1024)), "5 MB"),
            (self.photo(size=(299, 800)), "too small"),
        )
        for photo, reason in cases:
            self.assertIn(reason, photo_problem(photo), photo.name)

    def test_add_photos_page_refuses_a_bad_photo_and_keeps_the_colour(self):
        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "pw-Boss-1"))
        product = Product.objects.create(
            name="Red Dress", description="Soft cotton dress", price=500, sku="RED-1",
            category=Category.objects.create(name="Women"), brand=Brand.objects.create(name="B"),
        )
        data = {"product": product.pk, "color": "Light Blue"}
        data.update({f"image{n}": self.photo() for n in (1, 2, 4)})
        data["image3"] = SimpleUploadedFile("fake.jpg", b"only text")
        page = self.client.post(reverse("product_image"), data, follow=True)
        self.assertContains(page, "Photo 3: this file is damaged")
        self.assertContains(page, 'value="Light Blue"')
        self.assertFalse(ProductColorImage.objects.exists())
        with TemporaryDirectory() as folder, self.settings(MEDIA_ROOT=folder):
            data.update({f"image{n}": self.photo() for n in range(1, 5)})
            self.client.post(reverse("product_image"), data)
            self.assertEqual(ProductColorImage.objects.get().color, "Light Blue")


class CancelAndCashLimitTests(TestCase):
    """Real rows, so the money and the stock can be counted."""

    def setUp(self):
        from django.contrib.auth.models import User
        from accounts.models import Address, Customer
        from admin_app.models import Category, Product, ProductColorImage, ProductSize

        self.owner = User.objects.create_superuser("cancel-owner", "owner@example.com", "x")
        self.user = User.objects.create_user("cancel-buyer", "buyer@example.com", "x", is_staff=True)
        self.customer, _ = Customer.objects.get_or_create(user=self.user)
        category = Category.objects.create(name="Cancel test")
        product = Product.objects.create(name="Shirt", description="d", price=1000, sku="CANCEL-1", category=category)
        self.color = ProductColorImage.objects.create(
            product=product, color="Blue", image1="a.jpg", image2="a.jpg", image3="a.jpg", image4="a.jpg"
        )
        self.size = ProductSize.objects.create(productcolor=self.color, size="M", quantity=10)
        self.address = Address.objects.create(
            user=self.user, first_name="A", last_name="B", house_name="H", city="C", state="S",
            street_name="S", postal_code="1", country="India", phone_number="1",
        )

    def make_item(self, status="Order Placed", method="Stripe INR", paid=True):
        from cart_app.models import Order, OrderItem

        order = Order.objects.create(
            customer=self.customer, payment_method=method, paid=paid, total=1899, discounted_price=200
        )
        return OrderItem.objects.create(order=order, status=status, product=self.color, each_price=1000, size="M", qty=2)

    def cancel(self, item):
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        self.client.post(reverse("cancel_order", args=[item.pk]))
        item.refresh_from_db()
        self.size.refresh_from_db()
        return self.balance(), self.size.quantity, item.status

    def balance(self):
        from cart_app.models import Wallet

        return Wallet.objects.get(user=self.user).balance

    def test_a_paid_item_is_refunded_only_once(self):
        item = self.make_item()
        self.assertEqual(self.cancel(item), (1800, 12, "Cancelled"))
        self.assertEqual(self.cancel(item), (1800, 12, "Cancelled"))

    def test_shipped_delivered_and_returned_items_are_not_cancelled(self):
        for status in ("Shipped", "Out for Delivery", "Delivered", "Returned"):
            for method in ("Stripe INR", "COD"):
                with self.subTest(status=status, method=method):
                    self.assertEqual(self.cancel(self.make_item(status, method, method != "COD")), (0, 10, status))

    def test_cash_and_unpaid_items_give_no_money(self):
        self.assertEqual(self.cancel(self.make_item(method="COD", paid=False)), (0, 12, "Cancelled"))
        self.assertEqual(self.cancel(self.make_item("Pending", paid=False)), (0, 12, "Pending"))

    def test_paid_but_sold_out_gives_money_and_no_stock(self):
        self.assertEqual(self.cancel(self.make_item("Pending")), (1800, 10, "Cancelled"))

    def test_cash_on_delivery_stops_at_the_limit(self):
        from cart_app.models import CartItem, Order, User_Cart

        cart, _ = User_Cart.objects.get_or_create(customer=self.customer)
        line = CartItem.objects.create(user_cart=cart, product=self.color, product_size="M", quantity=3)
        self.client.force_login(self.user, backend="django.contrib.auth.backends.ModelBackend")
        data = {"select_address": self.address.pk, "payment_method": "COD"}
        self.client.post(reverse("place_order"), data)  # 3000 + 99 delivery
        self.assertEqual((Order.objects.count(), CartItem.objects.count()), (0, 1))
        line.quantity = 2
        line.save()
        self.client.post(reverse("place_order"), data)
        self.assertEqual((Order.objects.get().total, CartItem.objects.count()), (2099, 0))
