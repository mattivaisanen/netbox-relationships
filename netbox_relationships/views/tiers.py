"""Pages of network tiers."""

from netbox.object_actions import AddObject, BulkDelete, BulkExport, BulkImport
from netbox.views import generic
from utilities.views import register_model_view

from .. import filtersets, forms, tables
from ..models import NetworkTier


@register_model_view(NetworkTier, 'list', path='', detail=False)
class NetworkTierListView(generic.ObjectListView):
    queryset = NetworkTier.objects.prefetch_related('roles', 'tags')
    filterset = filtersets.NetworkTierFilterSet
    filterset_form = forms.NetworkTierFilterForm
    table = tables.NetworkTierTable
    # Only the actions that have a page here.
    actions = (AddObject, BulkImport, BulkExport, BulkDelete)
    template_name = 'netbox_relationships/networktier_list.html'


@register_model_view(NetworkTier)
class NetworkTierView(generic.ObjectView):
    queryset = NetworkTier.objects.prefetch_related('roles')


@register_model_view(NetworkTier, 'add', detail=False)
@register_model_view(NetworkTier, 'edit')
class NetworkTierEditView(generic.ObjectEditView):
    queryset = NetworkTier.objects.all()
    form = forms.NetworkTierForm


@register_model_view(NetworkTier, 'delete')
class NetworkTierDeleteView(generic.ObjectDeleteView):
    queryset = NetworkTier.objects.all()


@register_model_view(NetworkTier, 'bulk_import', path='import', detail=False)
class NetworkTierBulkImportView(generic.BulkImportView):
    queryset = NetworkTier.objects.all()
    model_form = forms.NetworkTierImportForm


@register_model_view(NetworkTier, 'bulk_delete', path='delete', detail=False)
class NetworkTierBulkDeleteView(generic.BulkDeleteView):
    queryset = NetworkTier.objects.all()
    filterset = filtersets.NetworkTierFilterSet
    table = tables.NetworkTierTable
