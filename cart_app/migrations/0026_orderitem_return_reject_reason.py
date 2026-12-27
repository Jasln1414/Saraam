from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cart_app", "0025_delete_mymodel"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderitem",
            name="return_reject_reason",
            field=models.TextField(blank=True, null=True),
        ),
    ]
