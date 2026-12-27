from io import BytesIO
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _rupees(amount):
    # The built-in PDF fonts have no rupee sign, so "Rs." is used instead.
    return f"Rs. {amount or 0:,}"


def build_invoice_pdf(order, items, address):
    """Return the PDF for a whole order, using the amounts saved with it."""
    styles = getSampleStyleSheet()
    normal = styles["Normal"]

    def text(value, style=normal):
        return Paragraph(escape(str(value)), style)

    story = [
        text("SARAAM", styles["Title"]),
        text("Invoice", styles["Heading2"]),
        text(f"Order ID: {order.tracking_id}"),
        text(f"Date: {timezone.localtime(order.created_at):%d %B %Y}"),
        text(f"Payment method: {order.payment_method}"),
    ]
    payment = order.payment
    if payment and payment.success and order.payment_method == "Stripe USD":
        story.append(text(f"Amount charged: ${payment.amount:,.2f}"))

    story += [Spacer(1, 12), text("Delivered to", styles["Heading3"])]
    if address:
        place = [
            address.house_name, address.city, address.state,
            address.postal_code, address.country,
        ]
        story += [
            text(f"{address.first_name} {address.last_name}"),
            text(", ".join(str(part) for part in place if part)),
            text(f"Phone: {address.phone_number}"),
            text(f"Email: {address.email}"),
        ]
    story.append(Spacer(1, 18))

    rows = [["Product", "Size", "Qty", "Price", "Total"]]
    for item in items:
        name = item.product.product.name if item.product else "Product"
        if item.status in ("Cancelled", "Returned"):
            name += f" ({item.status})"
        price = item.each_price or 0
        rows.append(
            [text(name), item.size, item.qty, _rupees(price), _rupees(price * item.qty)]
        )
    first_total = len(rows)
    rows.append(["Subtotal", "", "", "", _rupees(order.subtotal)])
    if order.discounted_price:
        rows.append(["Discount", "", "", "", f"- {_rupees(order.discounted_price)}"])
    rows.append(["Shipping", "", "", "", _rupees(order.shipping_charge)])
    rows.append(["Total", "", "", "", _rupees(order.total)])

    table = Table(rows, colWidths=[210, 45, 40, 90, 95], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f2f2f2")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
                ("LINEABOVE", (0, first_total), (-1, first_total), 1, colors.black),
                ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story += [table, Spacer(1, 24), text("Thank you for your order!")]

    output = BytesIO()
    SimpleDocTemplate(
        output, pagesize=A4, title=f"Invoice {order.tracking_id}", author="SARAAM"
    ).build(story)
    return output.getvalue()
