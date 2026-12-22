"""Forms of relationships entered by hand."""
from django import forms
from django.core.exceptions import FieldError, MultipleObjectsReturned, ObjectDoesNotExist
from django.utils.translation import gettext_lazy as _

from netbox.forms import PrimaryModelBulkEditForm, PrimaryModelFilterSetForm, PrimaryModelForm, PrimaryModelImportForm
from utilities.forms import add_blank_choice
from utilities.forms.fields import (
    CommentField,
    CSVChoiceField,
    CSVContentTypeField,
    CSVModelChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    GenericObjectChoiceField,
    TagFilterField,
)
from utilities.forms.mixins import GenericObjectFormMixin
from utilities.forms.rendering import FieldSet

from .. import access
from ..choices import CategoryChoices, CriticalityChoices, ImpactChoices, StatusChoices
from ..models import Relationship, RelationshipType
from .common import linkable_types


class RelationshipForm(GenericObjectFormMixin, PrimaryModelForm):
    source = GenericObjectChoiceField(
        label=_('From'), content_type_queryset=linkable_types(), selector=True, hx_target_id='from',
    )
    type = DynamicModelChoiceField(label=_('Type'), queryset=RelationshipType.objects.all())
    target = GenericObjectChoiceField(
        label=_('To'), content_type_queryset=linkable_types(), selector=True, hx_target_id='to',
    )
    comments = CommentField()

    fieldsets = (
        FieldSet('source', name=_('From (the dependent object)'), html_id='from'),
        FieldSet('type', 'impact', 'label', name=_('Relationship')),
        FieldSet('target', name=_('To (the required object)'), html_id='to'),
        FieldSet('group', 'group_min', name=_('Redundancy')),
        FieldSet('status', 'criticality', 'description', 'tags', name=_('Details')),
    )

    class Meta:
        model = Relationship
        fields = (
            'type', 'impact', 'label', 'group', 'group_min', 'status', 'criticality', 'description', 'owner',
            'comments', 'tags',
        )


class RelationshipBulkEditForm(PrimaryModelBulkEditForm):
    type = DynamicModelChoiceField(label=_('Type'), queryset=RelationshipType.objects.all(), required=False)
    status = forms.ChoiceField(label=_('Status'), choices=add_blank_choice(StatusChoices), required=False)
    criticality = forms.ChoiceField(
        label=_('Criticality'), choices=add_blank_choice(CriticalityChoices), required=False,
    )
    impact = forms.ChoiceField(label=_('Impact'), choices=add_blank_choice(ImpactChoices), required=False)
    label = forms.CharField(label=_('Label'), max_length=100, required=False)
    group = forms.CharField(label=_('Redundancy group'), max_length=50, required=False)
    group_min = forms.IntegerField(label=_('Minimum required'), min_value=1, required=False)
    description = forms.CharField(label=_('Description'), max_length=200, required=False)

    model = Relationship
    fieldsets = (FieldSet('type', 'status', 'criticality', 'impact', 'label', 'group', 'group_min', 'description'),)
    nullable_fields = ('description', 'comments', 'impact', 'label', 'group')


class _ObjectByNameMixin:
    """
    Import columns for one end: `<end>_type` plus `<end>_id` or
    `<end>_name` (looked up by the model's name field).
    """

    def _resolve_end(self, end):
        data = self.cleaned_data
        content_type = data.get(f'{end}_type')
        pk, name = data.get(f'{end}_id'), data.get(f'{end}_name')
        if content_type is None:
            return
        objects = access.viewable(content_type.model_class(), access.current_user())
        if pk:
            if not objects.filter(pk=pk).exists():
                self.add_error(f'{end}_id', _('This object does not exist.'))
            return
        if not name:
            self.add_error(f'{end}_name', _('Enter an ID or a name.'))
            return
        try:
            data[f'{end}_id'] = objects.get(name=name).pk
        except (ObjectDoesNotExist, MultipleObjectsReturned, FieldError):
            # None, several, or a type without a name field (cables).
            self.add_error(f'{end}_name', _('There is no {type} with the name "{name}", or there is more '
                                            'than one.').format(
                type=objects.model._meta.verbose_name, name=name,
            ))


class RelationshipImportForm(_ObjectByNameMixin, PrimaryModelImportForm):
    type = CSVModelChoiceField(
        label=_('Type'), queryset=RelationshipType.objects.all(), to_field_name='slug',
        help_text=_('Slug of the relationship type'),
    )
    source_type = CSVContentTypeField(
        label=_('Source type'), queryset=linkable_types(), help_text=_('For example, dcim.device'),
    )
    source_id = forms.IntegerField(label=_('Source ID'), required=False)
    source_name = forms.CharField(label=_('Source name'), required=False, help_text=_('Used when no ID is entered'))
    target_type = CSVContentTypeField(
        label=_('Target type'), queryset=linkable_types(), help_text=_('For example, ipam.service'),
    )
    target_id = forms.IntegerField(label=_('Target ID'), required=False)
    target_name = forms.CharField(label=_('Target name'), required=False, help_text=_('Used when no ID is entered'))
    status = CSVChoiceField(label=_('Status'), choices=StatusChoices, required=False)
    criticality = CSVChoiceField(label=_('Criticality'), choices=CriticalityChoices, required=False)
    impact = CSVChoiceField(label=_('Impact'), choices=ImpactChoices, required=False,
                            help_text=_('hard, soft or none. Leave blank to use the default of the '
                                        'relationship type'))

    class Meta:
        model = Relationship
        fields = (
            'type', 'source_type', 'source_id', 'source_name', 'target_type', 'target_id', 'target_name',
            'status', 'criticality', 'impact', 'label', 'group', 'group_min', 'description', 'owner', 'comments',
            'tags',
        )

    def clean(self):
        super().clean()
        self._resolve_end('source')
        self._resolve_end('target')
        for end in ('source', 'target'):
            if self.cleaned_data.get(f'{end}_id'):
                setattr(self.instance, f'{end}_id', self.cleaned_data[f'{end}_id'])
        return self.cleaned_data


class RelationshipFilterForm(PrimaryModelFilterSetForm):
    model = Relationship
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('type_id', 'category', 'status', 'criticality', name=_('Relationship')),
        FieldSet('source_type', 'target_type', name=_('Source and Target')),
    )
    type_id = DynamicModelMultipleChoiceField(
        label=_('Type'), queryset=RelationshipType.objects.all(), required=False,
    )
    category = forms.MultipleChoiceField(label=_('Category'), choices=CategoryChoices, required=False)
    status = forms.MultipleChoiceField(label=_('Status'), choices=StatusChoices, required=False)
    criticality = forms.MultipleChoiceField(label=_('Criticality'), choices=CriticalityChoices, required=False)
    source_type = forms.ChoiceField(label=_('Source type'), required=False)
    target_type = forms.ChoiceField(label=_('Target type'), required=False)
    tag = TagFilterField(model)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [('', '---------')] + [
            (f'{ct.app_label}.{ct.model}', str(ct.model_class()._meta.verbose_name).capitalize())
            for ct in linkable_types() if ct.model_class() is not None
        ]
        self.fields['source_type'].choices = choices
        self.fields['target_type'].choices = choices
