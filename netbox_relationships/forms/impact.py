"""The impact analysis form."""
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext_lazy as _

from .common import linkable_types


class ImpactAddForm(forms.Form):
    """Adds one object to the impact analysis by type and name."""
    object_type = forms.ModelChoiceField(label=_('Object type'), queryset=ContentType.objects.none(), required=False)
    name = forms.CharField(label=_('Name'), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type'].queryset = linkable_types()
        self.fields['object_type'].label_from_instance = lambda ct: (
            str(ct.model_class()._meta.verbose_name).capitalize() if ct.model_class() else ct.model
        )
