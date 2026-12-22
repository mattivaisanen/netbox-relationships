"""Impact analysis, gaps and the service map."""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext as _

from .. import access, forms, impact, servicemap, settings
from ..graph import key, parse_key
from ..models import LogicalService
from .base import PluginView, objects_from


class ImpactView(PluginView):
    """Pick objects, see what fails with them. Everything travels in the URL, so a result can be shared."""
    permission = 'netbox_relationships.view_relationship'
    template_name = 'netbox_relationships/impact.html'

    def get(self, request):
        objects = objects_from(request)
        add_form = forms.ImpactAddForm(request.GET or None)
        # "Add" resolves a type and a name to one more object.
        if add_form.is_valid() and add_form.cleaned_data.get('object_type') and add_form.cleaned_data.get('name'):
            content_type = add_form.cleaned_data['object_type']
            name = add_form.cleaned_data['name'].strip()
            match = self._find(request, content_type, name)
            if match is None:
                messages.warning(request, _('There is no {type} with the name '
                                            '"{name}".').format(type=content_type.name, name=name))
            elif (content_type.pk, match.pk) not in objects:
                objects.append((content_type.pk, match.pk))
            add_form = forms.ImpactAddForm()

        scenario = 'maintenance' if request.GET.get('scenario') == 'maintenance' else 'failure'
        planned = request.GET.get('planned')
        include_planned = settings.get('include_planned_in_impact') if planned is None else planned == 'on'
        result = impact.analyse(request.user, objects, include_planned=include_planned) if objects else None
        keys = [key(*obj) for obj in objects]
        return render(request, self.template_name, {
            'add_form': add_form,
            'object_keys': keys,
            'scenario': scenario,
            'include_planned': include_planned,
            'result': result,
            'query': '&'.join(f'object={k}' for k in keys),
        })

    @staticmethod
    def _find(request, content_type, name):
        """The object of this type the user may view, by name, label (cables) or ID; or None."""
        model = content_type.model_class()
        if model is None:
            return None  # the type of a plugin that is no longer installed
        queryset = access.viewable(model, request.user)
        # Real columns only: a plugin's reverse relation can also be called "name".
        fields = {field.name for field in model._meta.concrete_fields}
        match = None
        if 'name' in fields:
            match = queryset.filter(name__iexact=name).first()
        if match is None and 'label' in fields:
            # Cables have a label, not a name.
            match = queryset.filter(label__iexact=name).first()
        number = name.lstrip('#')
        if match is None and number.isdecimal() and len(number) < 19:
            # "#12" or "12": by ID, as NetBox shows unlabelled cables (bigint at most).
            match = queryset.filter(pk=int(number)).first()
        return match


class GapsView(PluginView):
    """Where NetBox data is missing for automatic links (see gaps.py)."""
    permission = 'netbox_relationships.view_relationship'
    template_name = 'netbox_relationships/gaps.html'

    def get(self, request):
        from .. import gaps, gateways

        paths, paths_total = gaps.incomplete_paths(request.user)
        prefixes, prefixes_total = gaps.prefixes_without_gateway(request.user)
        devices, devices_total = gaps.undirected_devices(request.user)
        return render(request, self.template_name, {
            'paths': paths, 'paths_total': paths_total,
            'prefixes': prefixes, 'prefixes_total': prefixes_total,
            'devices': devices, 'devices_total': devices_total,
            'gateway_tag': gateways.tag_slug(),
            'limit': gaps.LIMIT,
        })


class ServiceMapView(PluginView):
    """Logical services and what they stand on, one band per layer."""
    permission = 'netbox_relationships.view_logicalservice'
    template_name = 'netbox_relationships/servicemap.html'

    def get(self, request):
        service = None
        if request.GET.get('service'):
            if not request.GET['service'].isdecimal():
                raise Http404
            service = get_object_or_404(
                LogicalService.objects.restrict(request.user, 'view'), pk=request.GET['service'])
        # The impact overlay shows what the impact page shows, so it needs the same permission.
        failed = objects_from(request, 'failed') if request.user.has_perm(ImpactView.permission) else []
        states, result = {}, None
        if failed:
            result = impact.analyse(request.user, failed)
            for node in result['failed'] + result['affected']:
                states[parse_key(node['id'])] = node.get('state', 'failed')
        data = servicemap.build(request.user, service=service, states=states)
        return render(request, self.template_name, {
            'map': data,
            'service': service,
            'services': LogicalService.objects.restrict(request.user, 'view').filter(parent__isnull=True),
            'result': result,
            'failed_query': '&'.join(f'failed={key(*obj)}' for obj in failed),
            'object_query': '&'.join(f'object={key(*obj)}' for obj in failed),
        })
