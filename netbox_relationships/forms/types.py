"""Forms of relationship types."""
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext_lazy as _

from netbox.forms import (
    OrganizationalModelBulkEditForm,
    OrganizationalModelFilterSetForm,
    OrganizationalModelForm,
    OrganizationalModelImportForm,
)
from utilities.forms import BOOLEAN_WITH_BLANK_CHOICES, add_blank_choice
from utilities.forms.fields import ColorField, ContentTypeMultipleChoiceField, CSVChoiceField, SlugField, TagFilterField
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import BulkEditNullBooleanSelect

from ..choices import CardinalityChoices, CategoryChoices, ImpactChoices
from ..models import RelationshipType
from .common import linkable_types


class RelationshipTypeForm(OrganizationalModelForm):
    slug = SlugField()
    source_types = ContentTypeMultipleChoiceField(
        label=_('Source types'), queryset=ContentType.objects.none(), required=False,
        help_text=_('Leave blank to allow all object types.'),
    )
    target_types = ContentTypeMultipleChoiceField(
        label=_('Target types'), queryset=ContentType.objects.none(), required=False,
        help_text=_('Leave blank to allow all object types.'),
    )

    fieldsets = (
        FieldSet('name', 'slug', 'forward_label', 'reverse_label', 'color', 'description', 'tags',
                 name=_('Relationship type')),
        FieldSet('category', 'impact', 'symmetric', 'allow_cycles', 'cardinality', 'require_description',
                 name=_('Behavior')),
        FieldSet('source_types', 'target_types', name=_('Allowed objects')),
    )

    class Meta:
        model = RelationshipType
        fields = (
            'name', 'slug', 'forward_label', 'reverse_label', 'color', 'category', 'impact', 'symmetric',
            'allow_cycles', 'cardinality', 'require_description', 'source_types', 'target_types', 'description',
            'owner', 'comments', 'tags',
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['source_types'].queryset = linkable_types()
        self.fields['target_types'].queryset = linkable_types()


class RelationshipTypeBulkEditForm(OrganizationalModelBulkEditForm):
    category = forms.ChoiceField(label=_('Category'), choices=add_blank_choice(CategoryChoices), required=False)
    impact = forms.ChoiceField(label=_('Impact'), choices=add_blank_choice(ImpactChoices), required=False)
    allow_cycles = forms.NullBooleanField(label=_('Allow loops'), required=False, widget=BulkEditNullBooleanSelect())
    require_description = forms.NullBooleanField(
        label=_('Require a reason'), required=False, widget=BulkEditNullBooleanSelect(),
    )
    color = ColorField(label=_('Color'), required=False)
    description = forms.CharField(label=_('Description'), max_length=200, required=False)

    model = RelationshipType
    fieldsets = (FieldSet('category', 'impact', 'allow_cycles', 'require_description', 'color', 'description'),)
    nullable_fields = ('description',)


class RelationshipTypeImportForm(OrganizationalModelImportForm):
    slug = SlugField()
    category = CSVChoiceField(label=_('Category'), choices=CategoryChoices, required=False)
    impact = CSVChoiceField(label=_('Impact'), choices=ImpactChoices, required=False)
    cardinality = CSVChoiceField(label=_('Cardinality'), choices=CardinalityChoices, required=False)

    class Meta:
        model = RelationshipType
        fields = (
            'name', 'slug', 'forward_label', 'reverse_label', 'category', 'impact', 'symmetric', 'allow_cycles',
            'cardinality', 'require_description', 'color', 'description', 'owner', 'comments', 'tags',
        )


class RelationshipTypeFilterForm(OrganizationalModelFilterSetForm):
    model = RelationshipType
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('category', 'impact', 'symmetric', 'allow_cycles', name=_('Behavior')),
    )
    category = forms.MultipleChoiceField(label=_('Category'), choices=CategoryChoices, required=False)
    impact = forms.MultipleChoiceField(label=_('Impact'), choices=ImpactChoices, required=False)
    symmetric = forms.NullBooleanField(
        label=_('Symmetric'), required=False, widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES),
    )
    allow_cycles = forms.NullBooleanField(
        label=_('Allow loops'), required=False, widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES),
    )
    tag = TagFilterField(model)
