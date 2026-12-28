"""Product search with PostgreSQL. It also understands spelling mistakes."""
import re

from django.contrib.postgres.search import TrigramWordSimilarity
from django.db import connection
from django.db.models import Case, FloatField, Q, Value, When
from django.db.models.functions import Coalesce, Concat

from admin_app.models import Product

MAX_WORDS = 8
MAX_RESULTS = 500
SIMILAR_ENOUGH = 0.35  # 1 is the same word, 0 has nothing in common


def _words(text):
    """The words to look for: "2 T shirts" becomes "2", "t-shirt"."""
    text = re.sub(r"\bt[ -]?shirt", "t-shirt", (text or "").casefold())
    words = []
    for word in re.findall(r"\w+(?:-\w+)*", text)[:MAX_WORDS]:
        # One is enough to find many: "dresses" looks for "dress", "shirts" for "shirt"
        if len(word) > 4 and word.endswith(("sses", "ches", "shes", "xes")):
            word = word[:-2]
        elif len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.append(word)
    return words


def search_product_ids(text):
    """Ids of the products that match, best match first."""
    words = _words(text)
    if not words:
        return []

    on_postgresql = connection.vendor == "postgresql"
    products = Product.objects.filter(is_deleted=False)
    score = Value(0.0, output_field=FloatField())
    for number, word in enumerate(words):
        # From the start of a word, so "earing" does not find "wearing"
        starts = (r"\m" if on_postgresql else r"\b") + re.escape(word)
        in_title = Q(name__iregex=starts) | Q(brand__name__iregex=starts) | Q(category__name__iregex=starts)
        contains = in_title | Q(type__iregex=starts) | Q(description__iregex=starts) | Q(
            pk__in=Product.objects.filter(color_image__color__iregex=starts, color_image__is_deleted=False)
        )
        if len(word) < 4 or not on_postgresql or products.filter(contains).exists():
            products = products.filter(contains)
            score += Case(
                When(name__iregex=starts, then=Value(3.0)),
                When(in_title, then=Value(2.0)),
                default=Value(1.0),
                output_field=FloatField(),
            )
        else:
            # Nobody has this word, so it may be a spelling mistake: "neklace" finds "necklace"
            title = Concat(
                "name", Value(" "), Coalesce("brand__name", Value("")), Value(" "), "category__name", Value(" "), "type"
            )
            alike = TrigramWordSimilarity(word, title)
            products = products.annotate(**{f"alike{number}": alike}).filter(**{f"alike{number}__gte": SIMILAR_ENOUGH})
            score += alike
    return list(products.annotate(score=score).order_by("-score", "name", "pk").values_list("pk", flat=True)[:MAX_RESULTS])
