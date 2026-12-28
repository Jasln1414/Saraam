from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.contrib.postgres.indexes import GinIndex
from django.db.models.functions import Lower
from django.dispatch import receiver
from django.db.models.signals import post_save
from django.utils import timezone


# Create your models here.
def normalize_sku(value):
    if value is None:
        return None
    normalized = value.strip().upper()
    return normalized or None


def validate_discount_dates(start_date, end_date, end_field):
    errors = {}
    if (start_date is None) != (end_date is None):
        errors[end_field] = "Provide both discount dates or leave both empty."
    elif start_date and end_date and start_date > end_date:
        errors[end_field] = "Discount end date must be on or after the start date."

    if errors:
        raise ValidationError(errors)


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    cat_image = models.ImageField(upload_to="images/category", blank=True)
    is_listed = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Category"
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name


class Brand(models.Model):
    name = models.CharField(max_length=50)
    description = models.TextField(blank=True, null=True)
    is_deleted = models.BooleanField(default=False)
    is_listed = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class CategoryOffer(models.Model):
    category = models.OneToOneField(Category, on_delete=models.CASCADE)
    offer_name = models.CharField(max_length=100, null=True, blank=True)
    discount_percentage = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)
    start_date = models.DateField(auto_now_add=True)
    end_date = models.DateField()

    discount_percentage_usd = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    discount_percentage_inr = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    discount_start_date_usd = models.DateField(null=True, blank=True)
    discount_end_date_usd = models.DateField(null=True, blank=True)
    discount_start_date_inr = models.DateField(null=True, blank=True)
    discount_end_date_inr = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_percentage_usd__gte=0)
                & Q(discount_percentage_usd__lte=100),
                name="category_offer_usd_pct_ck",
            ),
            models.CheckConstraint(
                condition=Q(discount_percentage_inr__gte=0)
                & Q(discount_percentage_inr__lte=100),
                name="category_offer_inr_pct_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        discount_start_date_usd__isnull=True,
                        discount_end_date_usd__isnull=True,
                    )
                    | Q(
                        discount_start_date_usd__isnull=False,
                        discount_end_date_usd__isnull=False,
                        discount_start_date_usd__lte=F("discount_end_date_usd"),
                    )
                ),
                name="category_offer_usd_dates_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        discount_start_date_inr__isnull=True,
                        discount_end_date_inr__isnull=True,
                    )
                    | Q(
                        discount_start_date_inr__isnull=False,
                        discount_end_date_inr__isnull=False,
                        discount_start_date_inr__lte=F("discount_end_date_inr"),
                    )
                ),
                name="category_offer_inr_dates_ck",
            ),
        ]

    def clean(self):
        super().clean()
        validate_discount_dates(
            self.discount_start_date_usd,
            self.discount_end_date_usd,
            "discount_end_date_usd",
        )
        validate_discount_dates(
            self.discount_start_date_inr,
            self.discount_end_date_inr,
            "discount_end_date_inr",
        )

    def __str__(self):
        return f"{self.category.name} - {self.discount_percentage}% DISCOUNT FROM {self.start_date} :- {self.end_date}"


class Product(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    percentage = models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)], default=0
    )
    price_usd = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    price_inr = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    discount_percentage_usd = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    discount_percentage_inr = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    discount_start_date_usd = models.DateField(null=True, blank=True)
    discount_end_date_usd = models.DateField(null=True, blank=True)
    discount_start_date_inr = models.DateField(null=True, blank=True)
    discount_end_date_inr = models.DateField(null=True, blank=True)
    sku = models.CharField(max_length=64, null=True, blank=False)
    category = models.ForeignKey(
        Category, related_name="category", on_delete=models.CASCADE, null=False
    )
    brand = models.ForeignKey(
        Brand, related_name="brand", on_delete=models.CASCADE, null=True, blank=True
    )
    type = models.CharField(max_length=100, default="Clothing")
    created_at = models.DateTimeField(auto_now_add=True)
    per_expiry_date = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_listed = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(price_usd__isnull=True) | Q(price_usd__gte=0),
                name="product_usd_price_ck",
            ),
            models.CheckConstraint(
                condition=Q(price_inr__isnull=True) | Q(price_inr__gte=0),
                name="product_inr_price_ck",
            ),
            models.CheckConstraint(
                condition=Q(discount_percentage_usd__gte=0)
                & Q(discount_percentage_usd__lte=100),
                name="product_usd_pct_ck",
            ),
            models.CheckConstraint(
                condition=Q(discount_percentage_inr__gte=0)
                & Q(discount_percentage_inr__lte=100),
                name="product_inr_pct_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        discount_start_date_usd__isnull=True,
                        discount_end_date_usd__isnull=True,
                    )
                    | Q(
                        discount_start_date_usd__isnull=False,
                        discount_end_date_usd__isnull=False,
                        discount_start_date_usd__lte=F("discount_end_date_usd"),
                    )
                ),
                name="product_usd_dates_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        discount_start_date_inr__isnull=True,
                        discount_end_date_inr__isnull=True,
                    )
                    | Q(
                        discount_start_date_inr__isnull=False,
                        discount_end_date_inr__isnull=False,
                        discount_start_date_inr__lte=F("discount_end_date_inr"),
                    )
                ),
                name="product_inr_dates_ck",
            ),
            models.UniqueConstraint(
                Lower("sku"),
                condition=Q(sku__isnull=False) & ~Q(sku=""),
                name="product_sku_ci_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["is_deleted", "is_listed", "created_at"], name="product_shown_created_idx"),
            # Finds a few letters anywhere in the name without reading every product
            GinIndex(fields=["name"], opclasses=["gin_trgm_ops"], name="product_name_trgm_idx"),
        ]

    def clean(self):
        super().clean()
        self.sku = normalize_sku(self.sku)

        if self._state.adding and not self.sku:
            raise ValidationError({"sku": "A SKU is required for new products."})

        validate_discount_dates(
            self.discount_start_date_usd,
            self.discount_end_date_usd,
            "discount_end_date_usd",
        )
        validate_discount_dates(
            self.discount_start_date_inr,
            self.discount_end_date_inr,
            "discount_end_date_inr",
        )

    def save(self, *args, **kwargs):
        self.sku = normalize_sku(self.sku)
        self.clean()
        super().save(*args, **kwargs)

    @property
    def offer_percent(self):
        """The discount in use today: the product's own, or its category's if that is bigger."""
        today = timezone.now().date()
        category_offer = CategoryOffer.objects.filter(
            category=self.category, is_active=True, start_date__lte=today, end_date__gte=today
        ).first()
        return max(self.percentage, category_offer.discount_percentage if category_offer else 0)

    @property
    def offer_price(self):
        return round(self.price - (self.offer_percent * self.price / 100), 2)


class ProductColorImage(models.Model):
    product = models.ForeignKey(
        Product, related_name="color_image", on_delete=models.CASCADE
    )
    color = models.CharField(max_length=50)
    image1 = models.ImageField(upload_to="images/product")
    image2 = models.ImageField(upload_to="images/product")
    image3 = models.ImageField(upload_to="images/product")
    image4 = models.ImageField(upload_to="images/product")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_listed = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.product.name} {self.color}"


class ProductSize(models.Model):
    productcolor = models.ForeignKey(
        ProductColorImage, related_name="size", on_delete=models.CASCADE
    )
    size = models.CharField(max_length=50)
    quantity = models.PositiveIntegerField(default=0)
    sku = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_listed = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("sku"),
                condition=Q(sku__isnull=False) & ~Q(sku=""),
                name="product_size_sku_ci_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["productcolor", "size"], name="product_size_lookup_idx"),
        ]

    def save(self, *args, **kwargs):
        self.sku = normalize_sku(self.sku)
        super().save(*args, **kwargs)

    def __str__(self):
        product_name = self.productcolor.product.name
        return f"{product_name} {self.productcolor.color} - {self.size}"


@receiver(post_save, sender=ProductSize)
def product_stock_management(sender, instance, **kwargs):
    product_color_image = instance.productcolor
    if all(size.quantity == 0 for size in product_color_image.size.all()):
        product_color_image.is_listed = False
        product_color_image.save(update_fields=["is_listed"])




   

class Coupon(models.Model):
    coupon_code = models.CharField(max_length=100, unique=True)
    coupon_name = models.CharField(max_length=50)
    discount_percentage = models.IntegerField(default=0)
    minimum_amount = models.PositiveBigIntegerField(blank=True, default=0)
    maximum_amount = models.PositiveBigIntegerField(blank=True, default=0)
    is_active = models.BooleanField(default=True)
    added_date = models.DateTimeField(auto_now_add=True)
    expiry_date = models.DateTimeField(null=True, blank=True)
    usage_limit = models.PositiveIntegerField(null=True, blank=True)
    used_count = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.coupon_code} till {self.expiry_date} for {self.usage_limit} Customers."


