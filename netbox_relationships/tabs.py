"""
The "Relationships" and "Dependency graph" tabs on object pages. Registered
from ready() for every model in the `object_types` setting (or
constants.TAB_MODELS), so they work on core and plugin models alike.
"""
import logging

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from netbox.views import generic
from utilities.views import ViewTab, get_default_template, register_model_view

from . import access, jobs, paths, settings
from .choices import CriticalityChoices, ImpactChoices, StatusChoices
from .constants import MANUAL, TAB_MODELS
from .graph import EDGE_FIELDS, key, neighbours, not_shared_copies, note_of, parse_key, resolve, shared_copy
from .models import EdgeIndex

logger = logging.getLogger('netbox_relationships.tabs')

PERMISSION = 'netbox_relationships.view_relationship'


def edge_count(obj):
    """
    Links touching the object, or running through it (a cable, port or
    panel). NetBox passes a tab's badge no user, so it is read from the request.
    """
    ct = ContentType.objects.get_for_model(obj)
    return access.limit_links(EdgeIndex.objects.filter(
        Q(source_type=ct, source_id=obj.pk) | Q(target_type=ct, target_id=obj.pk)
        | Q(hops__contains=[key(ct.pk, obj.pk)]),
    ), access.current_user()).filter(not_shared_copies()).count()


def choice(choices, value):
    """(label, colour) of a choice value, for badges."""
    labels = {item[0]: item[1] for item in choices.CHOICES}
    return labels.get(value, value), choices.colors.get(value)


#: Readable names of edge origins (derived.py spec keys), for the Origin column.
ORIGIN_LABELS = {
    MANUAL: _('Manual'),
    'vm_cluster': _('VM placement'),
    'cluster_hosts': _('Cluster hosts'),
    'service_parent': _('Service'),
    'cables': _('Cables'),
    'power': _('Power'),
    'circuits': _('Circuit'),
    'virtual_chassis': _('Virtual chassis'),
    'logical_parent': _('Service parent'),
    'placement': _('Placement'),
    'ip_prefix': _('IP / prefix'),
    'management': _('Management'),
    'device_bays': _('Device bay'),
    'rule': _('Rule'),
}

#: Hops worth naming in a link's cabling: cables, patch panels, circuits and
#: wireless links. Ports and interfaces are left out to keep it short.
SHOWN_HOPS = ('dcim.cable', 'dcim.device', 'circuits.circuit', 'wireless.wirelesslink')


def link_kind(row, me):
    """'needs', 'needed_by' or 'other' for an edge row seen from `me`."""
    if row['symmetric'] or row['impact'] == ImpactChoices.NONE:
        return 'other'
    return 'needs' if (row['source_type_id'], row['source_id']) == me else 'needed_by'


def _hop_nodes(user, rows):
    """{hop key: node dict} for the hops worth naming on these rows."""
    wanted = set()
    shown_types = set()
    for label in SHOWN_HOPS:
        app_label, model = label.split('.')
        try:
            shown_types.add(ContentType.objects.get_by_natural_key(app_label, model).pk)
        except ContentType.DoesNotExist:
            continue
    for row in rows:
        for hop in row.get('hops') or ():
            parsed = parse_key(hop)
            if parsed and parsed[0] in shown_types:
                wanted.add(parsed)
    return {key(*node): data for node, data in resolve(user, wanted).items()}


def _cabling(row, hop_nodes):
    """The named hops of one row, in path order."""
    return [hop_nodes[hop] for hop in row.get('hops') or () if hop in hop_nodes]


def rows_for(user, obj):
    """
    The Relationships tab's tables: {'needs': [...], 'needed_by': [...],
    'other': [...], 'through': [...]}, each row a dict. "Needs" and "needed
    by" hold links that carry impact; "other" holds connections and
    informational links; "through" the links whose cable path runs through
    this object (a cable, port, patch panel or circuit). Manual and derived
    links are mixed, with their origin on each row. Several cable paths
    between the same two objects are folded into one row with a count.
    """
    found = neighbours(obj, user)
    ct = ContentType.objects.get_for_model(obj)
    me = (ct.pk, obj.pk)
    through = access.limit_links(EdgeIndex.objects.filter(hops__contains=[key(*me)]), user)
    through = list(through.filter(not_shared_copies()).values(*EDGE_FIELDS))
    others = {other for _row, other in found['needs'] + found['needed_by']}
    others |= {(r['source_type_id'], r['source_id']) for r in through}
    others |= {(r['target_type_id'], r['target_id']) for r in through}
    nodes = resolve(user, others | {me})
    all_rows = [row for row, _other in found['needs'] + found['needed_by']] + through
    hop_nodes = _hop_nodes(user, all_rows)
    out = {'needs': [], 'needed_by': [], 'other': [], 'through': [], 'via_stack': 0}
    folded = {}
    seen = set()
    for row, other in found['needs'] + found['needed_by']:
        if shared_copy(row):
            # Not listed, but this stack member does get out through it.
            if (row['source_type_id'], row['source_id']) == me:
                out['via_stack'] += 1
            continue
        if row['pk'] in seen:
            continue
        seen.add(row['pk'])
        outgoing = (row['source_type_id'], row['source_id']) == me
        kind = link_kind(row, me)
        fold_key = (kind, row['origin'], row['label'], outgoing, other, row['group'], row['status'])
        note = note_of(row, nodes)
        path = {'note': note, 'hops': _cabling(row, hop_nodes)}
        if fold_key in folded and row['origin'] != MANUAL:
            entry = folded[fold_key]
            entry['link_count'] += row['link_count']
            entry['paths'].append(path)
            continue
        entry = {
            'label': row['label'] if outgoing or row['symmetric'] else row['reverse_label'],
            'note': note,
            'other': nodes[other],
            'status': choice(StatusChoices, row['status']),
            'status_value': row['status'],
            'criticality': choice(CriticalityChoices, row['criticality']),
            'criticality_value': row['criticality'],
            'impact': choice(ImpactChoices, row['impact']),
            'impact_value': row['impact'],
            'relationship_id': row['relationship_id'],
            'manual': row['origin'] == MANUAL,
            'origin': ORIGIN_LABELS.get(row['origin'], row['origin']),
            'group': row['group'],
            'group_min': row['group_min'],
            'link_count': row['link_count'],
            'color': row['color'],
            'paths': [path],
        }
        folded[fold_key] = entry
        out[kind].append(entry)
    for row in through:
        source, target = (row['source_type_id'], row['source_id']), (row['target_type_id'], row['target_id'])
        out['through'].append({
            'source': nodes[source], 'target': nodes[target], 'label': row['label'],
            'note': note_of(row, nodes), 'impact': choice(ImpactChoices, row['impact']), 'impact_value': row['impact'],
            'status': choice(StatusChoices, row['status']),
            'status_value': row['status'], 'hops': _cabling(row, hop_nodes),
        })
    for name in ('needs', 'needed_by', 'other'):
        out[name].sort(key=lambda r: (not r['manual'], r['label'], r['other']['label']))
    out['through'].sort(key=lambda r: (r['source']['label'], r['target']['label']))
    return out


#: A card with more links than this lists them by kind of link, with counts.
GROUP_ABOVE = 10


def grouped(rows):
    """
    [{'label', 'kind', 'rows'}]: rows by link label and the other end's kind
    ("is the uplink of", "Access switch"), most first. None for a short list.
    """
    if len(rows) <= GROUP_ABOVE:
        return None
    groups = {}
    for row in rows:
        groups.setdefault((row['label'], row['other']['kind']), []).append(row)
    return [{'label': label, 'kind': kind, 'rows': items}
            for (label, kind), items in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))]


class _TabView(generic.ObjectView):
    """A ViewTab's permission only hides the tab, so the page checks it too."""

    def get(self, request, **kwargs):
        if not request.user.has_perm(PERMISSION):
            raise PermissionDenied
        return super().get(request, **kwargs)


class RelationshipsTabView(_TabView):
    template_name = 'netbox_relationships/object_relationships.html'
    tab = ViewTab(label=_('Relationships'), badge=edge_count, permission=PERMISSION, weight=2100)

    def get_extra_context(self, request, instance):
        ct = ContentType.objects.get_for_model(instance)
        rows = rows_for(request.user, instance)
        object_key = f'{ct.pk}:{instance.pk}'
        add_many = reverse('plugins:netbox_relationships:relationship_add_many')
        return {
            'base_template': get_default_template(type(instance)),
            'rows': rows,
            'groups': {name: grouped(rows[name]) for name in ('needs', 'needed_by', 'other')},
            # Also for a stack member whose only way out is another member's uplink.
            'paths': paths.analyse(request.user, (ct.pk, instance.pk)) if rows['needs'] or rows['via_stack'] else None,
            'impact_url': f"{reverse('plugins:netbox_relationships:impact')}?object={object_key}",
            'can_add': request.user.has_perm('netbox_relationships.add_relationship'),
            'refreshing': jobs.refresh_waiting(),
            'object_key': object_key,
            'add_needs_url': f'{add_many}?object={object_key}&direction=needs&return_url={request.path}',
            'add_needed_by_url': f'{add_many}?object={object_key}&direction=needed_by&return_url={request.path}',
        }


class GraphTabView(_TabView):
    template_name = 'netbox_relationships/object_graph.html'
    tab = ViewTab(label=_('Dependency graph'), permission=PERMISSION, weight=2110)

    def get_extra_context(self, request, instance):
        ct = ContentType.objects.get_for_model(instance)
        return {
            'base_template': get_default_template(type(instance)),
            'object_key': f'{ct.pk}:{instance.pk}',
            'default_depth': settings.depth(),
            'depth_choices': range(1, settings.get('max_depth') + 1),
            'version': asset_version(),
        }


def asset_version():
    from . import NetBoxRelationshipsConfig
    return NetBoxRelationshipsConfig.version


def tab_models():
    labels = settings.get('object_types') or TAB_MODELS
    found = []
    for label in labels:
        try:
            found.append(apps.get_model(label))
        except (LookupError, ValueError):
            logger.warning('netbox_relationships: unknown object type %r in object_types', label)
    return found


def register():
    for model in tab_models():
        name = model._meta.model_name
        attrs = {'queryset': model.objects.all(), '__module__': __name__}
        register_model_view(model, 'relationships', path='relationships')(
            type(f'{name}RelationshipsTab', (RelationshipsTabView,), dict(attrs)),
        )
        register_model_view(model, 'dependency_graph', path='dependency-graph')(
            type(f'{name}GraphTab', (GraphTabView,), dict(attrs)),
        )
