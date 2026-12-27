from django.contrib import admin
from django import forms

from .forms import validate_product_sku
from .models import Brand, Category, Product, ProductColorImage, ProductSize


class ProductAdminForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["sku"].required = self.instance._state.adding

    def clean_sku(self):
        return validate_product_sku(
            self.cleaned_data.get("sku"),
            product=self.instance,
        )

    def _get_validation_exclusions(self):
        exclude = super()._get_validation_exclusions()
        if not self.instance._state.adding and not self.instance.sku:
            exclude.add("sku")
        return exclude


class ProductAdmin(admin.ModelAdmin):
    form = ProductAdminForm


# Register your models here.

admin.site.register(Category)
admin.site.register(Product, ProductAdmin)
admin.site.register(ProductColorImage)
admin.site.register(ProductSize)
admin.site.register(Brand)

