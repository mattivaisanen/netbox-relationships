"""Forms of relationship rules."""
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from dcim.models import Device
from netbox.forms import PrimaryModelBulkEditForm, PrimaryModelFilterSetForm, PrimaryModelForm
from utilities.forms import BOOLEAN_WITH_BLANK_CHOICES, add_blank_choice
from utilities.forms.fields import (
    CommentField,
    ContentTypeChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    TagFilterField,
)
from utilities.forms.rendering import FieldSet
from utilities.forms.utils import get_field_value
from utilities.forms.widgets import BulkEditNullBooleanSelect, HTMXSelect

from .. import access
from ..choices import CriticalityChoices, ImpactChoices, RuleDirectionChoices, StatusChoices
from ..models import RelationshipRule, RelationshipType, RuleScope, RuleTarget
from ..rules import log_new_rule
from ..scope import kinds_for
from .common import linkable_type, linkable_types, type_label
from .scope import SCOPE_SHOWN, parse_scope_field, scope_field, scope_kind_groups, scope_picker


def filterable_types():
    """Linkable object types that NetBox can filter (they have a filter set)."""
    from netbox.registry import registry
    labels = set(registry['filtersets'])
    return linkable_types().filter(pk__in=[
        ct.pk for ct in linkable_types() if f'{ct.app_label}.{ct.model}' in labels
    ])


class RelationshipRuleForm(PrimaryModelForm):
    """
    A rule: which objects (type, scope rows and filter), which way, and the
    target objects. Changing either object type redraws the form (HTMX), so
    the scope kinds and the target search fit the type picked.
    """
    source_type = ContentTypeChoiceField(
        label=_('Object type'), queryset=ContentType.objects.none(), widget=HTMXSelect(),
        help_text=_('The type of objects that the rule applies to.'),
    )
    source_filter = forms.CharField(
        label=_('Filter'), max_length=1000, required=False,
        help_text=_('Optional. Filter the list of this object type in NetBox. Then copy the address of the '
                    'list, or the part after the "?", and paste it here.'),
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
            self.fields[name].label_from_instance = type_label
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
                '%(n)d more target is kept. It has another type, or you do not have permission to view it.',
                '%(n)d more targets are kept. They have another type, or you do not have permission to view '
                'them.', kept) % {'n': kept}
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
                    self.add_error(name, _('These objects are both included and excluded: {objects}.').format(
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
            (f'{ct.app_label}.{ct.model}', type_label(ct)) for ct in filterable_types()
        ]
