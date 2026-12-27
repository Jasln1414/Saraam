from datetime import date, datetime
from decimal import Decimal

from datetime import timedelta

from django import forms
from django.utils import timezone
from django.core.exceptions import ValidationError

from admin_app.models import Category, CategoryOffer, Coupon, Product, normalize_sku


class CategoryOfferForm(forms.ModelForm):
    class Meta:
        model = CategoryOffer
        # Only what the shop uses to work out the offer price
        fields = ["category", "offer_name", "discount_percentage", "end_date", "is_active"]
        labels = {"discount_percentage": "Discount percentage (5 to 90)", "end_date": "Offer ends on"}
        widgets = {
            "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(is_deleted=False).order_by("name")
        self.fields["offer_name"].required = True
        # The calendar starts from tomorrow, the first day the shop accepts
        self.fields["end_date"].widget.attrs["min"] = (timezone.now().date() + timedelta(days=1)).isoformat()


class CouponForm(forms.Form):
    coupon_code = forms.RegexField(
        r"^[A-Za-z0-9]{3,20}$", label="Coupon code",
        error_messages={"invalid": "The coupon code must be 3 to 20 letters or numbers, without spaces."},
        widget=forms.TextInput(attrs={"placeholder": "Such as WELCOME10", "autocomplete": "off"}),
    )
    name = forms.CharField(max_length=50, label="Coupon name", widget=forms.TextInput(attrs={"placeholder": "Such as Welcome Offer"}))
    discount_percentage = forms.IntegerField(min_value=5, max_value=100, label="Discount percentage (5 to 100)")
    usage_limit = forms.IntegerField(min_value=1, label="Uses for each customer")
    minimum_amount = forms.IntegerField(min_value=100, label="Lowest order total (₹)")
    maximum_amount = forms.IntegerField(min_value=100, label="Highest order total (₹)")
    end_date = forms.DateField(label="Coupon ends on", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def __init__(self, *args, coupon=None, **kwargs):
        self.coupon = coupon
        if coupon:
            kwargs["initial"] = {
                "coupon_code": coupon.coupon_code, "name": coupon.coupon_name,
                "discount_percentage": coupon.discount_percentage, "usage_limit": coupon.usage_limit,
                "minimum_amount": coupon.minimum_amount, "maximum_amount": coupon.maximum_amount,
                "end_date": coupon.expiry_date and (
                    timezone.localtime(coupon.expiry_date) if timezone.is_aware(coupon.expiry_date) else coupon.expiry_date
                ).date(),
            }
        super().__init__(*args, **kwargs)
        self.fields["end_date"].widget.attrs["min"] = (timezone.now().date() + timedelta(days=1)).isoformat()

    def clean_coupon_code(self):
        code = self.cleaned_data["coupon_code"]
        others = Coupon.objects.filter(coupon_code__iexact=code)
        if self.coupon:
            others = others.exclude(pk=self.coupon.pk)
        if others.exists():
            raise ValidationError("This coupon already exists. Please choose another code.")
        return code

    def clean_end_date(self):
        end_date = self.cleaned_data["end_date"]
        if end_date <= timezone.now().date():
            raise ValidationError("The end date must be after today.")
        return end_date

    def clean(self):
        data = super().clean()
        low, high = data.get("minimum_amount"), data.get("maximum_amount")
        if low and high and low > high:
            raise ValidationError("The lowest order total cannot be more than the highest.")
        return data


class ProductSKUForm(forms.Form):
    sku = forms.CharField(
        max_length=64,
        strip=False,
        error_messages={"required": "Enter a product SKU."},
    )

    def __init__(self, *args, product=None, required=True, **kwargs):
        self.product = product
        super().__init__(*args, **kwargs)
        self.fields["sku"].required = required
        if product is not None:
            self.fields["sku"].initial = product.sku or ""

    def clean_sku(self):
        return validate_product_sku(self.cleaned_data["sku"], self.product)


def validate_product_sku(value, product=None):
    sku = normalize_sku(value)
    if not sku:
        if product is None:
            raise ValidationError("Enter a product SKU.")
        return product.sku or None

    duplicates = Product.objects.filter(sku__iexact=sku)
    if product is not None:
        duplicates = duplicates.exclude(pk=product.pk)
    if duplicates.exists():
        raise ValidationError("A product with this SKU already exists.")

    return sku


class ProductCreateForm(forms.Form):
    name = forms.CharField(max_length=100)
    category = forms.ChoiceField()
    type = forms.CharField(max_length=100)
    brand = forms.ChoiceField(required=False)
    sku = forms.CharField(
        max_length=64,
        strip=False,
        error_messages={"required": "Enter a product SKU."},
    )
    price = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        widget=forms.NumberInput(attrs={"step": "0.01"}),
        error_messages={"min_value": "Price must be greater than zero."},
    )
    percentage = forms.IntegerField(
        required=False,
        min_value=0,
        max_value=100,
        initial=0,
        error_messages={
            "min_value": "Offer percentage must be between 0 and 100.",
            "max_value": "Offer percentage must be between 0 and 100.",
        },
    )
    exp_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    description = forms.CharField(min_length=10, widget=forms.Textarea)
    price_usd = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0"),
        required=False,
        widget=forms.NumberInput(attrs={"step": "0.01"}),
    )
    price_inr = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0"),
        required=False,
        widget=forms.NumberInput(attrs={"step": "0.01"}),
    )
    discount_percentage_usd = forms.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        required=False,
        initial=Decimal("0"),
        widget=forms.NumberInput(attrs={"step": "0.01"}),
    )
    discount_percentage_inr = forms.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        required=False,
        initial=Decimal("0"),
        widget=forms.NumberInput(attrs={"step": "0.01"}),
    )
    discount_start_date_usd = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    discount_end_date_usd = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    discount_start_date_inr = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    discount_end_date_inr = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )

    def __init__(self, *args, categories=(), brands=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].choices = [("", "Select")] + [
            (str(category.pk), category.name) for category in categories
        ]
        self.fields["brand"].choices = [("", "Choose Brand")] + [
            (str(brand.pk), brand.name) for brand in brands
        ]

    def clean_sku(self):
        return validate_product_sku(self.cleaned_data["sku"])

    def clean(self):
        cleaned_data = super().clean()
        for currency in ("usd", "inr"):
            start_field = f"discount_start_date_{currency}"
            end_field = f"discount_end_date_{currency}"
            start_date = cleaned_data.get(start_field)
            end_date = cleaned_data.get(end_field)
            if (start_date is None) != (end_date is None):
                self.add_error(end_field, "Provide both discount dates or leave both empty.")
            elif start_date and end_date and start_date > end_date:
                self.add_error(
                    end_field,
                    "Discount end date must be on or after the start date.",
                )
        return cleaned_data


class ProductEditForm(ProductCreateForm):
    brand = forms.ChoiceField()
    sku = forms.CharField(max_length=64, strip=False, required=False)
    price = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0"),
        widget=forms.NumberInput(attrs={"step": "0.01"}),
    )
    description = forms.CharField(required=False, widget=forms.Textarea)

    def __init__(self, *args, product, categories=(), brands=(), **kwargs):
        self.product = product
        initial = {
            "name": product.name,
            "category": str(product.category_id),
            "type": product.type,
            "brand": str(product.brand_id) if product.brand_id else "",
            "sku": product.sku or "",
            "price": product.price,
            "percentage": product.percentage,
            "exp_date": (
                product.per_expiry_date.date()
                if product.per_expiry_date
                else None
            ),
            "description": product.description,
            "price_usd": product.price_usd,
            "price_inr": product.price_inr,
            "discount_percentage_usd": product.discount_percentage_usd,
            "discount_percentage_inr": product.discount_percentage_inr,
            "discount_start_date_usd": product.discount_start_date_usd,
            "discount_end_date_usd": product.discount_end_date_usd,
            "discount_start_date_inr": product.discount_start_date_inr,
            "discount_end_date_inr": product.discount_end_date_inr,
        }
        initial.update(kwargs.pop("initial", {}))

        data = args[0] if args else kwargs.get("data")
        if data is not None:
            data = data.copy()
            for field_name, value in initial.items():
                if field_name not in data:
                    data[field_name] = self._input_value(value)
            if args:
                args = (data, *args[1:])
            else:
                kwargs["data"] = data

        super().__init__(
            *args,
            categories=categories,
            brands=brands,
            initial=initial,
            **kwargs,
        )

    def clean_sku(self):
        return validate_product_sku(self.cleaned_data["sku"], self.product)

    @staticmethod
    def _input_value(value):
        if value is None:
            return ""
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        return str(value)