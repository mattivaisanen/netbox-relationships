"""
Functions other plugins may call when this plugin is installed. They read
only; their names and return values are kept stable between releases.

    from django.apps import apps
    if apps.is_installed('netbox_relationships'):
        from netbox_relationships.public import downstream_of
        for entry in downstream_of(cable, user=request.user):
            print(entry['label'], entry['state'])

Any NetBox object can be asked about: a device, a VM, a cable, a front or
rear port, a patch panel, a circuit. A cable or port affects the links
whose cable path runs through it.
"""
from django.contrib.contenttypes.models import ContentType

from . import impact, paths
from .graph import UP, Filters, edges_from, key

__all__ = ('downstream_of', 'links_of', 'single_points_of')


def _node(obj):
    return ContentType.objects.get_for_model(obj).pk, obj.pk


def downstream_of(*objects, user=None):
    """
    What stops working, works worse or loses its spare when these objects
    fail. A list of dicts, worst first:

        {'id': '<ct>:<pk>', 'label', 'kind', 'url', 'state': 'down' | 'degraded' | 'at_risk',
         'hops': int, 'object': the model instance (None if hidden)}

    With a user, objects the user may not view come back as hidden
    placeholders (no name, no object). Without one, nothing is hidden.
    """
    return impact.analyse(user, [_node(obj) for obj in objects])['affected']


def links_of(obj):
    """
    The links that touch `obj` or run through it, as (source key, label,
    target key, impact) tuples, keys as "<content type id>:<pk>".
    """
    node = _node(obj)
    rows = edges_from({node}, UP, Filters()) + edges_from({node}, 'down', Filters())
    found = {(key(r['source_type_id'], r['source_id']), r['label'], key(r['target_type_id'], r['target_id']),
              r['impact']) for r in rows}
    for row, _hop in impact.cut_links({node}, Filters()).values():
        found.add((key(row['source_type_id'], row['source_id']), row['label'],
                   key(row['target_type_id'], row['target_id']), row['impact']))
    return sorted(found)


def single_points_of(obj, user=None):
    """
    What `obj` cannot lose: {'single_points': [...], 'spares': [...],
    'shared_cabling': [...]}, each a list of node dicts (see downstream_of()).
    """
    result = paths.analyse(user, _node(obj))
    return {name: result[name] for name in ('single_points', 'spares', 'shared_cabling')}
