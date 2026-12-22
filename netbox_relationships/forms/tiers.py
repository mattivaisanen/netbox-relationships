"""Forms of network tiers."""
from django import forms
from django.utils.translation import gettext_lazy as _

from dcim.models import DeviceRole
from netbox.forms import OrganizationalModelFilterSetForm, OrganizationalModelForm, OrganizationalModelImportForm
from utilities.forms.fields import (
    CSVModelMultipleChoiceField,
    DynamicModelMultipleChoiceField,
    SlugField,
    TagFilterField,
)
from utilities.forms.rendering import FieldSet

from ..models import NetworkTier
from ..validation import roles_in_other_tiers


class _OneTierPerRoleMixin:
    """Refuses device roles that are already in another tier."""

    def clean(self):
        super().clean()
        taken = roles_in_other_tiers(self.cleaned_data.get('roles') or (), self.instance.pk)
        if taken:
            self.add_error('roles', _('These roles already belong to another tier: '
                                      '{list}').format(list=', '.join(taken)))
        return self.cleaned_data


class NetworkTierForm(_OneTierPerRoleMixin, OrganizationalModelForm):
    slug = SlugField()
    roles = DynamicModelMultipleChoiceField(label=_('Device roles'), queryset=DeviceRole.objects.all(), required=False)

    fieldsets = (
        FieldSet('name', 'slug', 'level', 'roles', 'description', 'tags', name=_('Network tier')),
    )

    class Meta:
        model = NetworkTier
        fields = ('name', 'slug', 'level', 'roles', 'description', 'owner', 'comments', 'tags')

    def clean(self):
        super().clean()
        # A role in two tiers would make cable directions ambiguous.
        roles = self.cleaned_data.get('roles') or []
        taken = NetworkTier.objects.exclude(pk=self.instance.pk).filter(roles__in=roles).values_list(
            'roles__name', 'name').distinct()
        taken = [(role, tier) for role, tier in taken if role in {r.name for r in roles}]
        if taken:
            raise forms.ValidationError({'roles': _('These roles already belong to another tier: {list}').format(
                list=', '.join(f'{role} ({tier})' for role, tier in taken))})
        return self.cleaned_data


class NetworkTierImportForm(_OneTierPerRoleMixin, OrganizationalModelImportForm):
    slug = SlugField()
    roles = CSVModelMultipleChoiceField(
        label=_('Device roles'), queryset=DeviceRole.objects.all(), to_field_name='slug', required=False,
        help_text=_('Role slugs separated by commas'),
    )

    class Meta:
        model = NetworkTier
        fields = ('name', 'slug', 'level', 'roles', 'description', 'owner', 'comments', 'tags')


class NetworkTierFilterForm(OrganizationalModelFilterSetForm):
    model = NetworkTier
    fieldsets = (FieldSet('q', 'filter_id', 'tag'),)
    tag = TagFilterField(model)
