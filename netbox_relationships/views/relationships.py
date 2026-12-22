"""Pages of relationships entered by hand."""

from netbox.views import generic
from utilities.views import register_model_view

from .. import access, filtersets, forms, tables
from ..models import Relationship


@register_model_view(Relationship, 'list', path='', detail=False)
class RelationshipListView(generic.ObjectListView):
    queryset = Relationship.objects.select_related('type', 'source_type', 'target_type').prefetch_related('tags')
    filterset = filtersets.RelationshipFilterSet
    filterset_form = forms.RelationshipFilterForm
    table = tables.RelationshipTable


@register_model_view(Relationship)
class RelationshipView(generic.ObjectView):
    queryset = Relationship.objects.select_related('type')

    def get_extra_context(self, request, instance):
        visible = access.visible_keys(request.user, access.ends_of([instance]))
        return {
            'title': access.relationship_name(instance, request.user),
            'hide_source': (instance.source_type_id, instance.source_id) not in visible,
            'hide_target': (instance.target_type_id, instance.target_id) not in visible,
        }


@register_model_view(Relationship, 'add', detail=False)
@register_model_view(Relationship, 'edit')
class RelationshipEditView(generic.ObjectEditView):
    queryset = Relationship.objects.all()
    form = forms.RelationshipForm


@register_model_view(Relationship, 'delete')
class RelationshipDeleteView(generic.ObjectDeleteView):
    queryset = Relationship.objects.all()


@register_model_view(Relationship, 'bulk_import', path='import', detail=False)
class RelationshipBulkImportView(generic.BulkImportView):
    queryset = Relationship.objects.all()
    model_form = forms.RelationshipImportForm


@register_model_view(Relationship, 'bulk_edit', path='edit', detail=False)
class RelationshipBulkEditView(generic.BulkEditView):
    queryset = Relationship.objects.all()
    filterset = filtersets.RelationshipFilterSet
    table = tables.RelationshipTable
    form = forms.RelationshipBulkEditForm


@register_model_view(Relationship, 'bulk_delete', path='delete', detail=False)
class RelationshipBulkDeleteView(generic.BulkDeleteView):
    queryset = Relationship.objects.all()
    filterset = filtersets.RelationshipFilterSet
    table = tables.RelationshipTable
