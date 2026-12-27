from django import forms
from django import forms
from .models import Order
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Submit

from django import forms
from .models import Order
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Submit, Layout, Field, Fieldset


# forms.py
from django import forms

class ReasonForm(forms.Form):
    """A reason from a list, plus free text. The text is needed when the reason is Other."""

    REASONS = ()
    reason = forms.ChoiceField()
    details = forms.CharField(required=False, max_length=500)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].choices = [(reason, reason) for reason in self.REASONS]

    def clean(self):
        data = super().clean()
        if data.get("reason") == "Other" and not data.get("details"):
            raise forms.ValidationError("Please write the reason when you choose Other.")
        return data


class ReturnOrderForm(ReasonForm):
    REASONS = (
        "Damaged", "Wrong Item", "Wrong size", "Wrong colour", "Not as Described",
        "Poor quality", "Parts missing", "Arrived late", "Changed my mind", "Other",
    )


class RejectReturnForm(ReasonForm):
    REASONS = (
        "Item was used or washed", "Tags or packaging missing", "Damage happened after delivery",
        "A different item was sent back", "Return time is over", "This item can't be returned", "Other",
    )


def reason_text(data):
    """Reason and details as one line of text."""
    details = data.get("details")
    return data["reason"] + (f": {details}" if details else "")
