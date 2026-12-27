from django import template
from django.core.paginator import Paginator

register = template.Library()


@register.simple_tag(takes_context=True)
def paginate(context, items, per_page):
    """Return the current page of a list, using ?page= from the address."""
    request = context.get("request")
    items = items or []
    if hasattr(items, "order_by"):
        # A fixed order stops items repeating or going missing between pages.
        items = items.order_by(*items.query.order_by, "pk")
    if request is not None and request.method == "POST":
        # Results of a search form have no address to page through: show them all.
        per_page = max(len(items), 1)
    number = request.GET.get("page") if request is not None else 1
    return Paginator(items, per_page).get_page(number)


@register.inclusion_tag("includes/pagination.html", takes_context=True)
def page_links(context, page, anchor=""):
    """Show page buttons, keeping any search or filter in the address."""
    if not page or page.paginator.num_pages < 2:
        return {"page": None}
    query = context["request"].GET.copy()
    query.pop("page", None)
    return {
        "page": page,
        "numbers": page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1),
        "ellipsis": page.paginator.ELLIPSIS,
        "query": f"{query.urlencode()}&" if query else "",
        "anchor": f"#{anchor}" if anchor else "",
    }


@register.filter
def page_tone(name):
    """Body classes that give a shop section its own colour. Takes a section or category name."""
    from accounts.views import SHOP_SECTIONS

    name = str(name or "").strip().lower()
    for section, names in SHOP_SECTIONS.items():
        if section != "women" and (name == section or name in (n.lower() for n in names)):
            return f" toned {section}-side"
    return ""
