"""Every link, manual and derived."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _

from .. import access, tabs
from ..choices import ImpactChoices
from ..constants import MANUAL
from ..graph import EDGE_FIELDS, note_of, resolve
from ..models import EdgeIndex
from .base import PluginView


class LinkListView(PluginView):
    """
    Every link in the index, hand-made and worked out from NetBox, with its
    origin. Read only: hand-made links are edited from Relationships, the
    others by changing the NetBox data they come from.
    """
    permission = 'netbox_relationships.view_relationship'
    template_name = 'netbox_relationships/link_list.html'
    per_page = 50

    def get(self, request):
        links = access.limit_links(EdgeIndex.objects.all(), request.user)
        queryset = links.order_by('origin', 'pk')
        origin = request.GET.get('origin')
        if origin:
            queryset = queryset.filter(origin=origin)
        impacting = request.GET.get('impact')
        if impacting in ('hard', 'soft', 'none'):
            queryset = queryset.filter(impact=impacting)
        counts = dict(links.values_list('origin').annotate(n=Count('pk')).values_list('origin', 'n'))
        page = Paginator(queryset.values(*EDGE_FIELDS), self.per_page).get_page(request.GET.get('page'))
        rows = list(page.object_list)
        ends = {(r['source_type_id'], r['source_id']) for r in rows}
        ends |= {(r['target_type_id'], r['target_id']) for r in rows}
        nodes = resolve(request.user, ends)
        shown = [{
            'source': nodes[(r['source_type_id'], r['source_id'])],
            'target': nodes[(r['target_type_id'], r['target_id'])],
            'label': r['label'], 'note': note_of(r, nodes), 'symmetric': r['symmetric'],
            'impact': tabs.choice(ImpactChoices, r['impact']),
            'group': r['group'], 'group_min': r['group_min'], 'link_count': r['link_count'],
            'manual': r['origin'] == MANUAL, 'origin': tabs.ORIGIN_LABELS.get(r['origin'], r['origin']),
            'relationship_id': r['relationship_id'],
        } for r in rows]
        origins = sorted(
            ((value, tabs.ORIGIN_LABELS.get(value, value), n) for value, n in counts.items()),
            key=lambda item: (item[0] != MANUAL, str(item[1])),
        )
        query = request.GET.copy()
        query.pop('page', None)
        return render(request, self.template_name, {
            'links': shown, 'page': page, 'origins': origins, 'origin': origin, 'impact': impacting,
            'total': sum(counts.values()), 'query': query.urlencode(),
            'can_rebuild': request.user.has_perm('netbox_relationships.change_relationship'),
        })


class RebuildIndexView(PluginView):
    """
    Queues a full rebuild of the index (the nightly job, run now). It runs
    in NetBox's background worker, not in this request: on a large NetBox a
    rebuild can take longer than the web server waits for a response.
    """
    permission = 'netbox_relationships.change_relationship'

    def post(self, request):
        from ..jobs import RebuildRelationshipIndexJob, rebuild_waiting

        # One at a time: a second click while a rebuild waits or runs adds nothing.
        # (The nightly run sits there as "scheduled" and doesn't count.)
        if not rebuild_waiting():
            RebuildRelationshipIndexJob.enqueue(user=request.user)
            messages.success(request, _(
                'The links are being rebuilt in the background. Reload this page in a moment to see them.'
            ))
        else:
            messages.info(request, _('The links are already being rebuilt.'))
        return redirect('plugins:netbox_relationships:link_list')
