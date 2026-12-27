from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cart_app", "0026_orderitem_return_reject_reason"),
    ]

    operations = [
        migrations.AddField("orderitem", "delivered_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("orderitem", "return_approved_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("orderitem", "return_received_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            "orderitem",
            "return_condition",
            models.CharField(
                blank=True,
                choices=[("good", "Good, back in stock"), ("damaged", "Damaged, not for sale")],
                max_length=10,
                null=True,
            ),
        ),
    ]
