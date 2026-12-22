"""Pages of relationship types."""
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect
from django.utils.translation import gettext as _

from netbox.views import generic
from utilities.query import count_related
from utilities.views import register_model_view

from .. import filtersets, forms, tables
from ..constants import COMMON_TYPES
from ..models import Relationship, RelationshipType
from .base import PluginView, may_add


def _counted(queryset):
    """Relationship types with the count their table shows."""
    return queryset.annotate(relationship_count=count_related(Relationship, 'type'))


@register_model_view(RelationshipType, 'list', path='', detail=False)
class RelationshipTypeListView(generic.ObjectListView):
    queryset = _counted(RelationshipType.objects.prefetch_related('source_types', 'target_types', 'tags'))
    filterset = filtersets.RelationshipTypeFilterSet
    filterset_form = forms.RelationshipTypeFilterForm
    table = tables.RelationshipTypeTable


@register_model_view(RelationshipType)
class RelationshipTypeView(generic.ObjectView):
    queryset = RelationshipType.objects.all()

    def get_extra_context(self, request, instance):
        relationships = Relationship.objects.restrict(request.user, 'view').filter(type=instance)
        table = tables.RelationshipTable(relationships[:25], exclude=('type',))
        table.configure(request)
        return {'relationship_count': relationships.count(), 'relationships_table': table}


@register_model_view(RelationshipType, 'add', detail=False)
@register_model_view(RelationshipType, 'edit')
class RelationshipTypeEditView(generic.ObjectEditView):
    queryset = RelationshipType.objects.all()
    form = forms.RelationshipTypeForm


@register_model_view(RelationshipType, 'delete')
class RelationshipTypeDeleteView(generic.ObjectDeleteView):
    queryset = RelationshipType.objects.all()


@register_model_view(RelationshipType, 'bulk_import', path='import', detail=False)
class RelationshipTypeBulkImportView(generic.BulkImportView):
    queryset = RelationshipType.objects.all()
    model_form = forms.RelationshipTypeImportForm


@register_model_view(RelationshipType, 'bulk_edit', path='edit', detail=False)
class RelationshipTypeBulkEditView(generic.BulkEditView):
    queryset = _counted(RelationshipType.objects.all())
    filterset = filtersets.RelationshipTypeFilterSet
    table = tables.RelationshipTypeTable
    form = forms.RelationshipTypeBulkEditForm


@register_model_view(RelationshipType, 'bulk_delete', path='delete', detail=False)
class RelationshipTypeBulkDeleteView(generic.BulkDeleteView):
    queryset = _counted(RelationshipType.objects.all())
    filterset = filtersets.RelationshipTypeFilterSet
    table = tables.RelationshipTypeTable


class AddCommonTypesView(PluginView):
    """Creates the optional common relationship types that don't exist yet. Never changes existing ones."""
    permission = 'netbox_relationships.add_relationshiptype'

    def post(self, request):
        added = []
        with transaction.atomic():
            for name, slug, forward, backward, category, impact_value, symmetric, color in COMMON_TYPES:
                if RelationshipType.objects.filter(Q(slug=slug) | Q(name=name)).exists():
                    continue
                rtype = RelationshipType(
                    name=name, slug=slug, forward_label=forward, reverse_label=backward, category=category,
                    impact=impact_value, symmetric=symmetric, allow_cycles=symmetric, color=color,
                )
                rtype.full_clean()
                rtype.save()
                added.append(rtype)
            allowed = may_add(request.user, added)
            if not allowed:
                transaction.set_rollback(True)
        if not allowed:
            messages.error(request, _('Your permissions do not allow adding these relationship types.'))
        elif added:
            messages.success(request, _('Added: {names}').format(names=', '.join(str(rtype) for rtype in added)))
        else:
            messages.info(request, _('All common types are already there.'))
        return redirect('plugins:netbox_relationships:relationshiptype_list')
