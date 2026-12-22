"""Pages of logical services."""

from netbox.views import generic
from utilities.views import register_model_view

from .. import filtersets, forms, tables
from ..models import LogicalService


@register_model_view(LogicalService, 'list', path='', detail=False)
class LogicalServiceListView(generic.ObjectListView):
    queryset = LogicalService.objects.select_related('parent', 'tenant').prefetch_related('tags')
    filterset = filtersets.LogicalServiceFilterSet
    filterset_form = forms.LogicalServiceFilterForm
    table = tables.LogicalServiceTable


@register_model_view(LogicalService)
class LogicalServiceView(generic.ObjectView):
    queryset = LogicalService.objects.select_related('parent', 'tenant')

    def get_extra_context(self, request, instance):
        children = LogicalService.objects.restrict(request.user, 'view').filter(parent=instance)
        table = tables.LogicalServiceTable(children, exclude=('parent',))
        table.configure(request)
        return {'children_table': table}


@register_model_view(LogicalService, 'add', detail=False)
@register_model_view(LogicalService, 'edit')
class LogicalServiceEditView(generic.ObjectEditView):
    queryset = LogicalService.objects.all()
    form = forms.LogicalServiceForm


@register_model_view(LogicalService, 'delete')
class LogicalServiceDeleteView(generic.ObjectDeleteView):
    queryset = LogicalService.objects.all()


@register_model_view(LogicalService, 'bulk_import', path='import', detail=False)
class LogicalServiceBulkImportView(generic.BulkImportView):
    queryset = LogicalService.objects.all()
    model_form = forms.LogicalServiceImportForm


@register_model_view(LogicalService, 'bulk_edit', path='edit', detail=False)
class LogicalServiceBulkEditView(generic.BulkEditView):
    queryset = LogicalService.objects.all()
    filterset = filtersets.LogicalServiceFilterSet
    table = tables.LogicalServiceTable
    form = forms.LogicalServiceBulkEditForm


@register_model_view(LogicalService, 'bulk_delete', path='delete', detail=False)
class LogicalServiceBulkDeleteView(generic.BulkDeleteView):
    queryset = LogicalService.objects.all()
    filterset = filtersets.LogicalServiceFilterSet
    table = tables.LogicalServiceTable
