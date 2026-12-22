"""The scope rows of the rule form (how rows combine: see ../scope.py)."""
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext_lazy as _

from utilities.forms.fields import DynamicModelMultipleChoiceField

from ..scope import criteria_for, kinds_for

SCOPE_INCLUDE, SCOPE_EXCLUDE = 'include', 'exclude'


#: Sent with the rule form when its scope section was shown, so saving
#: knows that no rows means "no rows" (and not "left out by a script").
SCOPE_SHOWN = 'scope_shown'


def scope_field(label, exclude=False):
    """The rule form's picker for one row ("dcim.site" -> "scope_include__dcim__site")."""
    app_label, model = label.split('.')
    return f'scope_{SCOPE_EXCLUDE if exclude else SCOPE_INCLUDE}__{app_label}__{model}'


def parse_scope_field(name):
    """(label, exclude) of a name made by scope_field(), or None for any other name."""
    parts = name.split('__')
    if len(parts) != 3 or parts[0] not in (f'scope_{SCOPE_INCLUDE}', f'scope_{SCOPE_EXCLUDE}'):
        return None
    return f'{parts[1]}.{parts[2]}', parts[0] == f'scope_{SCOPE_EXCLUDE}'


def scope_model(label):
    try:
        return ContentType.objects.get_by_natural_key(*label.split('.')).model_class()
    except (ContentType.DoesNotExist, ValueError):
        return None


def scope_kind_groups(model):
    """The kind menu of a scope row, as [(group, [(label, name)])]: criteria, then the objects themselves."""
    if model is None:
        return []
    plural = str(model._meta.verbose_name_plural).capitalize()
    criteria = [(label, str(scope_model(label)._meta.verbose_name).capitalize())
                for label in criteria_for(model) if scope_model(label) is not None]
    groups = []
    if criteria:
        groups.append((_('{objects} by').format(objects=plural), criteria))
    groups.append((_('Specific objects'), [(model._meta.label_lower, plural)]))
    return groups


def scope_picker(label):
    """The objects picker of one scope row."""
    model = scope_model(label)
    return DynamicModelMultipleChoiceField(
        queryset=model.objects.all(), required=False, label=str(model._meta.verbose_name_plural).capitalize(),
    )


class ScopeRowForm(forms.Form):
    """One scope row on its own, drawn by the row view when a row is added or changed."""

    def __init__(self, model=None, exclude=False, label='', values=(), *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.exclude = exclude
        self.kind_groups = scope_kind_groups(model)
        # A kind the rule's object type does not offer starts the row over.
        self.label = label if label in kinds_for(model) else ''
        self.picker = None
        if self.label:
            name = scope_field(self.label, exclude)
            self.fields[name] = scope_picker(self.label)
            self.initial[name] = list(values)
            self.picker = self[name]
