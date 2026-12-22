"""Forms of logical services."""
from django import forms
from django.utils.translation import gettext_lazy as _

from netbox.forms import PrimaryModelBulkEditForm, PrimaryModelFilterSetForm, PrimaryModelForm, PrimaryModelImportForm
from tenancy.forms import TenancyFilterForm, TenancyForm
from tenancy.models import Tenant
from utilities.forms import add_blank_choice
from utilities.forms.fields import (
    CommentField,
    CSVChoiceField,
    CSVModelChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    TagFilterField,
)
from utilities.forms.rendering import FieldSet

from ..choices import CriticalityChoices, ServiceKindChoices, StatusChoices
from ..models import LogicalService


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
    kind = forms.ChoiceField(label=_('Type'), choices=add_blank_choice(ServiceKindChoices), required=False)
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
    kind = CSVChoiceField(label=_('Type'), choices=ServiceKindChoices, required=False)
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
    kind = forms.MultipleChoiceField(label=_('Type'), choices=ServiceKindChoices, required=False)
    parent_id = DynamicModelMultipleChoiceField(
        label=_('Part of'), queryset=LogicalService.objects.all(), required=False,
    )
    status = forms.MultipleChoiceField(label=_('Status'), choices=StatusChoices, required=False)
    criticality = forms.MultipleChoiceField(label=_('Criticality'), choices=CriticalityChoices, required=False)
    tag = TagFilterField(model)
