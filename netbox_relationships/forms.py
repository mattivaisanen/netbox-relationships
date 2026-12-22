from django import forms
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldError, MultipleObjectsReturned, ObjectDoesNotExist
from django.db.models import Count, Q
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from core.models import ObjectType
from dcim.models import Device, DeviceRole
from netbox.forms import (
    OrganizationalModelBulkEditForm,
    OrganizationalModelFilterSetForm,
    OrganizationalModelForm,
    OrganizationalModelImportForm,
    PrimaryModelBulkEditForm,
    PrimaryModelFilterSetForm,
    PrimaryModelForm,
    PrimaryModelImportForm,
)
from tenancy.forms import TenancyFilterForm, TenancyForm
from tenancy.models import Tenant
from utilities.forms import BOOLEAN_WITH_BLANK_CHOICES, add_blank_choice
from utilities.forms.fields import (
    ColorField,
    CommentField,
    ContentTypeChoiceField,
    ContentTypeMultipleChoiceField,
    CSVChoiceField,
    CSVContentTypeField,
    CSVModelChoiceField,
    CSVModelMultipleChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    GenericObjectChoiceField,
    SlugField,
    TagFilterField,
)
from utilities.forms.mixins import GenericObjectFormMixin
from utilities.forms.rendering import FieldSet
from utilities.forms.utils import get_field_value
from utilities.forms.widgets import BulkEditNullBooleanSelect, HTMXSelect

from . import access
from .choices import (
    CardinalityChoices,
    CategoryChoices,
    CriticalityChoices,
    ImpactChoices,
    RuleDirectionChoices,
    ServiceKindChoices,
    StatusChoices,
)
from .models import LogicalService, NetworkTier, Relationship, RelationshipRule, RelationshipType, RuleScope, RuleTarget
from .rules import log_new_rule
from .scope import criteria_for, kinds_for
from .validation import roles_in_other_tiers


def linkable_types():
    """
    Object types a relationship can join: NetBox objects with their own
    pages (those that can be bookmarked), this plugin's own left out except
    logical services.
    """
    linkable = ObjectType.objects.with_feature('bookmarks').values('pk')
    return ContentType.objects.filter(pk__in=linkable).exclude(
        app_label='netbox_relationships', model__in=('relationship', 'relationshiptype'),
    ).order_by('app_label', 'model')


#
# Relationship types
#

class RelationshipTypeForm(OrganizationalModelForm):
    slug = SlugField()
    source_types = ContentTypeMultipleChoiceField(
        label=_('Source types'), queryset=ContentType.objects.none(), required=False,
        help_text=_('Leave empty to allow any object.'),
    )
    target_types = ContentTypeMultipleChoiceField(
        label=_('Target types'), queryset=ContentType.objects.none(), required=False,
        help_text=_('Leave empty to allow any object.'),
    )

    fieldsets = (
        FieldSet('name', 'slug', 'forward_label', 'reverse_label', 'color', 'description', 'tags',
                 name=_('Relationship type')),
        FieldSet('category', 'impact', 'symmetric', 'allow_cycles', 'cardinality', 'require_description',
                 name=_('Behaviour')),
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
        FieldSet('category', 'impact', 'symmetric', 'allow_cycles', name=_('Behaviour')),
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


#
# Relationships
#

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
        FieldSet('source', name=_('From (the object that needs)'), html_id='from'),
        FieldSet('type', 'impact', 'label', name=_('Relationship')),
        FieldSet('target', name=_('To (the object that is needed)'), html_id='to'),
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
    group_min = forms.IntegerField(label=_('Needs at least'), min_value=1, required=False)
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
                self.add_error(f'{end}_id', _('No such object.'))
            return
        if not name:
            self.add_error(f'{end}_name', _('Give an ID or a name.'))
            return
        try:
            data[f'{end}_id'] = objects.get(name=name).pk
        except (ObjectDoesNotExist, MultipleObjectsReturned, FieldError):
            # None, several, or a type without a name field (cables).
            self.add_error(f'{end}_name', _('No single {type} named "{name}".').format(
                type=objects.model._meta.verbose_name, name=name,
            ))


class RelationshipImportForm(_ObjectByNameMixin, PrimaryModelImportForm):
    type = CSVModelChoiceField(
        label=_('Type'), queryset=RelationshipType.objects.all(), to_field_name='slug',
        help_text=_('Slug of the relationship type'),
    )
    source_type = CSVContentTypeField(
        label=_('Source type'), queryset=linkable_types(), help_text=_('Such as dcim.device'),
    )
    source_id = forms.IntegerField(label=_('Source ID'), required=False)
    source_name = forms.CharField(label=_('Source name'), required=False, help_text=_('Used when no ID is given'))
    target_type = CSVContentTypeField(
        label=_('Target type'), queryset=linkable_types(), help_text=_('Such as ipam.service'),
    )
    target_id = forms.IntegerField(label=_('Target ID'), required=False)
    target_name = forms.CharField(label=_('Target name'), required=False, help_text=_('Used when no ID is given'))
    status = CSVChoiceField(label=_('Status'), choices=StatusChoices, required=False)
    criticality = CSVChoiceField(label=_('Criticality'), choices=CriticalityChoices, required=False)
    impact = CSVChoiceField(label=_('Impact'), choices=ImpactChoices, required=False,
                            help_text=_("hard, soft or none. Empty: the type's default"))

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
        FieldSet('source_type', 'target_type', name=_('Ends')),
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


#
# Logical services
#

class LogicalServiceForm(TenancyForm, PrimaryModelForm):
    parent = DynamicModelChoiceField(label=_('Part of'), queryset=LogicalService.objects.all(), required=False)
    comments = CommentField()

    fieldsets = (
        FieldSet('name', 'kind', 'parent', 'status', 'criticality', 'link', 'description', 'tags',
                 name=_('Logical service')),
        FieldSet('tenant_group', 'tenant', name=_('Tenancy')),
    )

    class Meta:
        model = LogicalService
        fields = (
            'name', 'kind', 'parent', 'status', 'criticality', 'link', 'tenant_group', 'tenant', 'description',
            'owner', 'comments', 'tags',
        )


class LogicalServiceBulkEditForm(PrimaryModelBulkEditForm):
    kind = forms.ChoiceField(label=_('Kind'), choices=add_blank_choice(ServiceKindChoices), required=False)
    parent = DynamicModelChoiceField(label=_('Part of'), queryset=LogicalService.objects.all(), required=False)
    status = forms.ChoiceField(label=_('Status'), choices=add_blank_choice(StatusChoices), required=False)
    criticality = forms.ChoiceField(
        label=_('Criticality'), choices=add_blank_choice(CriticalityChoices), required=False,
    )
    tenant = DynamicModelChoiceField(label=_('Tenant'), queryset=Tenant.objects.all(), required=False)
    description = forms.CharField(label=_('Description'), max_length=200, required=False)

    model = LogicalService
    fieldsets = (FieldSet('kind', 'parent', 'status', 'criticality', 'tenant', 'description'),)
    nullable_fields = ('parent', 'tenant', 'description', 'comments')


class LogicalServiceImportForm(PrimaryModelImportForm):
    kind = CSVChoiceField(label=_('Kind'), choices=ServiceKindChoices, required=False)
    parent = CSVModelChoiceField(
        label=_('Part of'), queryset=LogicalService.objects.all(), to_field_name='name', required=False,
    )
    status = CSVChoiceField(label=_('Status'), choices=StatusChoices, required=False)
    criticality = CSVChoiceField(label=_('Criticality'), choices=CriticalityChoices, required=False)
    tenant = CSVModelChoiceField(label=_('Tenant'), queryset=Tenant.objects.all(), to_field_name='name',
                                 required=False)

    class Meta:
        model = LogicalService
        fields = (
            'name', 'kind', 'parent', 'status', 'criticality', 'tenant', 'link', 'description', 'owner',
            'comments', 'tags',
        )


class LogicalServiceFilterForm(TenancyFilterForm, PrimaryModelFilterSetForm):
    model = LogicalService
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('kind', 'parent_id', 'status', 'criticality', name=_('Service')),
        FieldSet('tenant_group_id', 'tenant_id', name=_('Tenancy')),
    )
    kind = forms.MultipleChoiceField(label=_('Kind'), choices=ServiceKindChoices, required=False)
    parent_id = DynamicModelMultipleChoiceField(
        label=_('Part of'), queryset=LogicalService.objects.all(), required=False,
    )
    status = forms.MultipleChoiceField(label=_('Status'), choices=StatusChoices, required=False)
    criticality = forms.MultipleChoiceField(label=_('Criticality'), choices=CriticalityChoices, required=False)
    tag = TagFilterField(model)


#
# Impact analysis
#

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


#
# Adding several relationships at once
#

#: Object pairs where "runs on" is the natural default type.
_HOSTING_PAIRS = {
    ('virtualization.virtualmachine', 'virtualization.cluster'),
    ('virtualization.virtualmachine', 'dcim.device'),
    ('ipam.service', 'virtualization.virtualmachine'),
    ('ipam.service', 'dcim.device'),
    ('netbox_relationships.logicalservice', 'virtualization.virtualmachine'),
    ('netbox_relationships.logicalservice', 'dcim.device'),
    ('netbox_relationships.logicalservice', 'ipam.service'),
}


def types_for(source_ct, target_ct):
    """Relationship types that allow this pair of object types."""
    queryset = RelationshipType.objects.all()
    if source_ct is not None:
        queryset = queryset.filter(Q(source_types__isnull=True) | Q(source_types=source_ct))
    if target_ct is not None:
        queryset = queryset.filter(Q(target_types__isnull=True) | Q(target_types=target_ct))
    return queryset.distinct().order_by('name')


def default_type(source_ct, target_ct, allowed):
    """The type most used for this pair, else "runs on" for hosting pairs, else "depends on"."""
    if source_ct is not None and target_ct is not None:
        used = Relationship.objects.filter(
            source_type=source_ct, target_type=target_ct, type__in=allowed,
        ).values('type').annotate(n=Count('pk')).order_by('-n').first()
        if used:
            return used['type']
        pair = (f'{source_ct.app_label}.{source_ct.model}', f'{target_ct.app_label}.{target_ct.model}')
        preferred = 'runs-on' if pair in _HOSTING_PAIRS else 'depends-on'
        found = allowed.filter(slug=preferred).values_list('pk', flat=True).first()
        if found:
            return found
    return allowed.values_list('pk', flat=True).first()


class EffectChoices:
    """The add form's "if it fails" question, mapped to impact."""
    DEFAULT = ''
    CHOICES = (
        (ImpactChoices.HARD, _('stops working')),
        (ImpactChoices.SOFT, _('works, but worse')),
        (ImpactChoices.NONE, _('is not affected (a note only)')),
        (DEFAULT, _("as the relationship type says")),
    )


class RelationshipAddManyForm(forms.Form):
    """
    One object, a direction ("needs" or "is needed by") and any number of
    other objects of one type: one relationship per other object.
    """
    direction = forms.ChoiceField(
        label=_('This object'), widget=forms.RadioSelect,
        choices=(('needs', _('needs these')), ('needed_by', _('is needed by these'))),
    )
    target_type = forms.ModelChoiceField(label=_('Object type'), queryset=ContentType.objects.none())
    targets = DynamicModelMultipleChoiceField(label=_('Objects'), queryset=Device.objects.none(), required=False)
    type = forms.ModelChoiceField(label=_('Relationship type'), queryset=RelationshipType.objects.none())
    impact = forms.ChoiceField(label=_('If what is needed fails, what needs it'), choices=EffectChoices.CHOICES,
                               required=False, widget=forms.RadioSelect)
    redundant = forms.BooleanField(
        label=_('These back each other up'), required=False,
        help_text=_('Put the new links in one redundancy group, such as two uplinks or two database replicas.'),
    )
    group = forms.CharField(label=_('Group name'), max_length=50, required=False, initial='redundant')
    group_min = forms.IntegerField(label=_('Needs at least'), min_value=1, initial=1, required=False)
    label = forms.CharField(label=_('Label'), max_length=100, required=False,
                            help_text=_('What the links are for, such as "SQL for reporting".'))
    status = forms.ChoiceField(label=_('Status'), choices=StatusChoices, initial=StatusChoices.ACTIVE)
    criticality = forms.ChoiceField(label=_('Criticality'), choices=CriticalityChoices,
                                    initial=CriticalityChoices.MEDIUM)
    description = forms.CharField(label=_('Reason'), max_length=200, required=False)

    def __init__(self, *args, obj=None, target_ct=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.obj = obj
        self.fields['target_type'].queryset = linkable_types()
        self.fields['target_type'].label_from_instance = lambda ct: (
            str(ct.model_class()._meta.verbose_name).capitalize() if ct.model_class() else ct.model
        )
        obj_ct = ContentType.objects.get_for_model(obj) if obj is not None else None
        direction = self.data.get('direction') or self.initial.get('direction') or 'needs'
        source_ct, dest_ct = (obj_ct, target_ct) if direction == 'needs' else (target_ct, obj_ct)
        allowed = types_for(source_ct, dest_ct)
        self.fields['type'].queryset = allowed
        self.fields['type'].initial = default_type(source_ct, dest_ct, allowed)
        if target_ct is not None and target_ct.model_class() is not None:
            model = target_ct.model_class()
            self.fields['targets'].queryset = model.objects.all()
            self.fields['targets'].required = True
        self.fields['impact'].initial = EffectChoices.DEFAULT

    def clean(self):
        data = super().clean()
        if data.get('redundant') and not data.get('group'):
            self.add_error('group', _('Give the group a name.'))
        return data


#
# Network tiers
#

class _OneTierPerRoleMixin:
    """Refuses device roles that are already in another tier."""

    def clean(self):
        super().clean()
        taken = roles_in_other_tiers(self.cleaned_data.get('roles') or (), self.instance.pk)
        if taken:
            self.add_error('roles', _('Already in another tier: {list}').format(list=', '.join(taken)))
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
            raise forms.ValidationError({'roles': _('Already in another tier: {list}').format(
                list=', '.join(f'{role} ({tier})' for role, tier in taken))})
        return self.cleaned_data


class NetworkTierImportForm(_OneTierPerRoleMixin, OrganizationalModelImportForm):
    slug = SlugField()
    roles = CSVModelMultipleChoiceField(
        label=_('Device roles'), queryset=DeviceRole.objects.all(), to_field_name='slug', required=False,
        help_text=_('Role slugs, comma separated'),
    )

    class Meta:
        model = NetworkTier
        fields = ('name', 'slug', 'level', 'roles', 'description', 'owner', 'comments', 'tags')


class NetworkTierFilterForm(OrganizationalModelFilterSetForm):
    model = NetworkTier
    fieldsets = (FieldSet('q', 'filter_id', 'tag'),)
    tag = TagFilterField(model)


#
# Relationship rules
#

def linkable_type(value):
    """The linkable content type with this pk (from a form or an address), or None."""
    return linkable_types().filter(pk=value).first() if str(value).isdecimal() else None


def filterable_types():
    """Linkable object types that NetBox can filter (they have a filter set)."""
    from netbox.registry import registry
    labels = set(registry['filtersets'])
    return linkable_types().filter(pk__in=[
        ct.pk for ct in linkable_types() if f'{ct.app_label}.{ct.model}' in labels
    ])


def _type_label(ct):
    return str(ct.model_class()._meta.verbose_name).capitalize() if ct.model_class() else ct.model


#
# Rule scope rows (like the calendar plugin's event scope; see scope.py)
#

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


def _model_of(label):
    try:
        return ContentType.objects.get_by_natural_key(*label.split('.')).model_class()
    except (ContentType.DoesNotExist, ValueError):
        return None


def scope_kind_groups(model):
    """The kind menu of a scope row, as [(group, [(label, name)])]: criteria, then the objects themselves."""
    if model is None:
        return []
    plural = str(model._meta.verbose_name_plural).capitalize()
    criteria = [(label, str(_model_of(label)._meta.verbose_name).capitalize())
                for label in criteria_for(model) if _model_of(label) is not None]
    groups = []
    if criteria:
        groups.append((_('{objects} by').format(objects=plural), criteria))
    groups.append((_('Specific objects'), [(model._meta.label_lower, plural)]))
    return groups


def scope_picker(label):
    """The objects picker of one scope row."""
    model = _model_of(label)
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


class RelationshipRuleForm(PrimaryModelForm):
    """
    A rule: which objects (type, scope rows and filter), which way, and the
    target objects. Changing either object type redraws the form (HTMX), so
    the scope kinds and the target search fit the type picked.
    """
    source_type = ContentTypeChoiceField(
        label=_('Object type'), queryset=ContentType.objects.none(), widget=HTMXSelect(),
        help_text=_('The kind of objects the rule picks.'),
    )
    source_filter = forms.CharField(
        label=_('Filter'), max_length=1000, required=False,
        help_text=_('Optional extra condition: filter the list view of that type, then paste its address '
                    '(or the part after "?").'),
    )
    target_type = ContentTypeChoiceField(
        label=_('Target type'), queryset=ContentType.objects.none(), widget=HTMXSelect(),
    )
    targets = DynamicModelMultipleChoiceField(label=_('Targets'), queryset=Device.objects.none(), required=False)
    # The type `targets` was drawn for, so a redraw knows when it changed.
    targets_for = forms.CharField(required=False, widget=forms.HiddenInput())
    type = DynamicModelChoiceField(label=_('Relationship type'), queryset=RelationshipType.objects.all())
    comments = CommentField()

    fieldsets = (
        FieldSet('name', 'enabled', 'description', 'tags', name=_('Rule')),
        FieldSet('source_type', name=_('Objects')),
        # Drawn as rows by inc/rule_scope.html.
        FieldSet(name=_('Scope'), html_id='scope_fields'),
        FieldSet('source_filter', name=_('Scope by filter')),
        FieldSet('direction', 'type', 'target_type', 'targets', name=_('Link')),
        FieldSet('impact', 'label', 'group', 'group_min', 'status', 'criticality', name=_('Details')),
    )

    class Meta:
        model = RelationshipRule
        fields = (
            'name', 'enabled', 'source_type', 'source_filter', 'direction', 'type', 'impact', 'label', 'group',
            'group_min', 'status', 'criticality', 'description', 'owner', 'comments', 'tags',
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['source_type'].queryset = linkable_types()
        self.fields['target_type'].queryset = linkable_types()
        for name in ('source_type', 'target_type'):
            self.fields[name].label_from_instance = _type_label
        self._setup_targets()
        self._setup_scope()

    def _setup_targets(self):
        """
        The form edits targets of one type: the one picked on the form, else
        the type of the rule's first target. Picking a type the rule has no
        targets of replaces the first type. Targets of other types (added
        through the REST API) and targets hidden from this user are kept.
        """
        targets = self.instance.rule_targets.all() if self.instance.pk else RuleTarget.objects.none()
        current = [(row.target_type_id, row.target_id) for row in targets]
        types = [type_id for type_id, _pk in current]
        prefilled = bool(get_field_value(self, 'target_type'))
        if types and not prefilled:
            self.initial['target_type'] = types[0]
        content_type = linkable_type(get_field_value(self, 'target_type'))
        type_id = content_type.pk if content_type is not None else None

        edited = type_id if type_id in types else types[0] if types else None
        #: The targets this form may remove.
        self.editable_targets = access.visible_keys(
            access.current_user(), {node for node in current if node[0] == edited})
        # Redrawn for another type: ids picked for the old one mean nothing now.
        drawn_for = self.initial.get('targets_for')
        if (types and not prefilled) or (drawn_for and str(drawn_for) != str(type_id)):
            self.initial['targets'] = [pk for node_type, pk in self.editable_targets if node_type == type_id]
        self.initial['targets_for'] = type_id

        kept = len(set(current) - self.editable_targets)
        if kept:
            self.fields['targets'].help_text = ngettext(
                '%(n)d more target, of another type or hidden from you, is kept.',
                '%(n)d more targets, of other types or hidden from you, are kept.', kept) % {'n': kept}
        if content_type is not None and content_type.model_class() is not None:
            self.fields['targets'].queryset = content_type.model_class().objects.all()
            self.fields['targets'].required = not kept

    @property
    def source_model(self):
        content_type = linkable_type(get_field_value(self, 'source_type'))
        return content_type.model_class() if content_type is not None else None

    def _setup_scope(self):
        """One picker field per scope row: from the form data, else from the rule's rows."""
        source = self.data if self.is_bound else self.initial
        values = {}
        kinds = kinds_for(self.source_model)
        rows = list(self.instance.scope_rows.select_related('object_type')) if self.instance.pk else []
        # Rows this user can't see are kept, unless their kind doesn't fit the rule's object type any more.
        self.kept_scope = access.hidden_keys(access.current_user(), {
            (row.object_type_id, row.object_id) for row in rows
            if f'{row.object_type.app_label}.{row.object_type.model}' in kinds
        })
        if SCOPE_SHOWN not in source:
            for row in rows:
                if (row.object_type_id, row.object_id) in self.kept_scope:
                    continue
                label = f'{row.object_type.app_label}.{row.object_type.model}'
                values.setdefault(scope_field(label, row.exclude), []).append(row.object_id)
        for key in source:
            if parse_scope_field(key):
                values[key] = source.getlist(key) if hasattr(source, 'getlist') else list(source[key] or ())
        self.scope_names = []
        # Include rows first, then exclude rows, each in the menu's order.
        for name in sorted(values, key=lambda n: (parse_scope_field(n)[1], kinds.index(parse_scope_field(n)[0])
                                                  if parse_scope_field(n)[0] in kinds else 0)):
            label, _exclude = parse_scope_field(name)
            if label not in kinds:
                continue  # left over from another object type
            self.fields[name] = scope_picker(label)
            if not self.is_bound:
                self.initial[name] = values[name]
            self.scope_names.append(name)

    @property
    def scope_rows(self):
        """The rows for the template: exclude, kind and picker of each."""
        groups = scope_kind_groups(self.source_model)
        return [
            {'exclude': parse_scope_field(name)[1], 'label': parse_scope_field(name)[0], 'picker': self[name],
             'kind_groups': groups}
            for name in self.scope_names
        ]

    def clean(self):
        super().clean()
        for name in self.scope_names:
            label, exclude = parse_scope_field(name)
            if exclude:
                both = set(self.cleaned_data.get(name) or ()) & set(self.cleaned_data.get(scope_field(label)) or ())
                if both:
                    self.add_error(name, _('Included and excluded at once: {objects}.').format(
                        objects=', '.join(str(obj) for obj in both)))
        return self.cleaned_data

    def save(self, *args, **kwargs):
        # The change log is written when the rule itself is saved. So an edit
        # saves targets and scope first; a new rule needs its pk before them.
        if self.instance.pk:
            self._save_targets(self.instance)
            self._save_scope(self.instance)
            return super().save(*args, **kwargs)
        rule = super().save(*args, **kwargs)
        self._save_targets(rule)
        self._save_scope(rule)
        log_new_rule(rule)
        return rule

    def _save_targets(self, rule):
        """Replace the targets the form showed with the ones picked."""
        type_id = self.cleaned_data['target_type'].pk
        wanted = {(type_id, obj.pk) for obj in self.cleaned_data.get('targets') or ()}
        have = set()
        for row in rule.rule_targets.all():
            node = (row.target_type_id, row.target_id)
            if node in self.editable_targets and node not in wanted:
                row.delete()
            else:
                have.add(node)
        for target_type_id, pk in sorted(wanted - have):
            RuleTarget.objects.create(rule=rule, target_type_id=target_type_id, target_id=pk)

    def _save_scope(self, rule):
        """Make the rule's scope rows match the pickers."""
        if SCOPE_SHOWN not in self.data and not self.scope_names:
            return  # sent without the scope section: leave the rows be
        wanted = {}
        for name in self.scope_names:
            _label, exclude = parse_scope_field(name)
            for obj in self.cleaned_data.get(name) or ():
                wanted[(ContentType.objects.get_for_model(obj).pk, obj.pk)] = exclude
        for row in rule.scope_rows.all():
            key = (row.object_type_id, row.object_id)
            if key in self.kept_scope:
                wanted.pop(key, None)
            elif key not in wanted:
                row.delete()
            elif wanted.pop(key) != row.exclude:
                row.exclude = not row.exclude
                row.save()
        for (type_id, object_id), exclude in wanted.items():
            RuleScope.objects.create(rule=rule, object_type_id=type_id, object_id=object_id, exclude=exclude)


class RelationshipRuleBulkEditForm(PrimaryModelBulkEditForm):
    enabled = forms.NullBooleanField(label=_('Enabled'), required=False, widget=BulkEditNullBooleanSelect())
    type = DynamicModelChoiceField(label=_('Relationship type'), queryset=RelationshipType.objects.all(),
                                   required=False)
    status = forms.ChoiceField(label=_('Status'), choices=add_blank_choice(StatusChoices), required=False)
    criticality = forms.ChoiceField(
        label=_('Criticality'), choices=add_blank_choice(CriticalityChoices), required=False,
    )
    impact = forms.ChoiceField(label=_('Impact'), choices=add_blank_choice(ImpactChoices), required=False)
    description = forms.CharField(label=_('Description'), max_length=200, required=False)

    model = RelationshipRule
    fieldsets = (FieldSet('enabled', 'type', 'status', 'criticality', 'impact', 'description'),)
    nullable_fields = ('description',)


class RelationshipRuleFilterForm(PrimaryModelFilterSetForm):
    model = RelationshipRule
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('enabled', 'source_type', 'direction', 'type_id', 'status', name=_('Rule')),
    )
    enabled = forms.NullBooleanField(
        label=_('Enabled'), required=False, widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES),
    )
    source_type = forms.ChoiceField(label=_('Object type'), required=False)
    direction = forms.MultipleChoiceField(label=_('Direction'), choices=RuleDirectionChoices, required=False)
    type_id = DynamicModelMultipleChoiceField(
        label=_('Relationship type'), queryset=RelationshipType.objects.all(), required=False,
    )
    status = forms.MultipleChoiceField(label=_('Status'), choices=StatusChoices, required=False)
    tag = TagFilterField(model)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['source_type'].choices = [('', '---------')] + [
            (f'{ct.app_label}.{ct.model}', _type_label(ct)) for ct in filterable_types()
        ]
