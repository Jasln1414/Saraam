from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("admin_app", "0009_shop_indexes"),
    ]

    operations = [
        # The PostgreSQL tool that compares words letter by letter
        TrigramExtension(),
        migrations.AddIndex(
            model_name="product",
            index=GinIndex(fields=["name"], name="product_name_trgm_idx", opclasses=["gin_trgm_ops"]),
        ),
    ]
