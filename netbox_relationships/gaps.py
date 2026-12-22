"""
Gaps: where NetBox data is missing for automatic links, so a dependency
chain stops early. Read only; shown on the Gaps page. Nothing here guesses
a link: each gap is something a person fixes in NetBox.

- Cable paths that stop early: an enabled interface whose cable path ends
  before another interface (a patch panel with nothing patched on the far
  side, a cable to nowhere).
- Prefixes without a gateway: a prefix with addresses on interfaces, but no
  gateway address inside it (see gateways.py), so the objects in it have no
  anchor.
- Devices without a direction: devices with network links, none of which
  could be directed (no gateway or circuit reached, no tiers).
"""
from bisect import bisect_left
from collections import defaultdict

from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db.models import Count, Max, Q

from . import access, gateways
from .lookups import model_of

#: Most rows listed per gap; the rest are counted.
LIMIT = 200

#: How long the list of prefixes in use is kept (see _prefixes_in_use()).
CACHE_SECONDS = 3600


def incomplete_paths(user):
    """(interfaces whose path stops early, total)."""
    Interface = model_of('dcim.interface')
    queryset = Interface.objects.restrict(user, 'view').filter(
        enabled=True, _path__isnull=False, _path__is_complete=False,
    ).select_related('device', '_path').order_by('device__name', 'name')
    total = queryset.count()
    rows = []
    ends = {}
    for interface in queryset[:LIMIT]:
        path = interface._path.path or []
        last = path[-1][0] if path and path[-1] else None
        rows.append({'interface': interface, 'last': last})
        if last:
            ends[last] = None
    # Name the last hop of each path (a front or rear port, a cable).
    by_type = defaultdict(list)
    for node in ends:
        ct_id, pk = (int(part) for part in node.split(':'))
        by_type[ct_id].append(pk)
    for ct_id, pks in by_type.items():
        model = ContentType.objects.get_for_id(ct_id).model_class()
        if model is None:
            continue
        for obj in access.viewable(model, user).filter(pk__in=pks):
            ends[f'{ct_id}:{obj.pk}'] = obj
    for row in rows:
        row['last'] = ends.get(row['last'])  # None when the user may not view it
    return rows, total


def prefixes_without_gateway(user):
    """(prefixes with addresses on interfaces but no gateway address, total)."""
    with_gateway = _hosts(gateways.gateway_addresses())
    queryset = model_of('ipam.prefix').objects.restrict(user, 'view').filter(pk__in=_prefixes_in_use())
    found = [
        prefix for prefix in queryset.select_related('vrf', 'vlan').order_by('vrf', 'prefix')
        if not _any_inside(with_gateway, prefix.prefix, prefix.vrf_id)
    ]
    return found[:LIMIT], len(found)


def _hosts(addresses):
    """{(IP version, VRF pk): [host as a number, ...]}, sorted, of these IP addresses."""
    hosts = defaultdict(list)
    for address, vrf_id in addresses.values_list('address', 'vrf_id'):
        hosts[(address.version, vrf_id)].append(int(address.ip))
    for values in hosts.values():
        values.sort()
    return hosts


def _any_inside(hosts, network, vrf_id):
    """True when one of the `hosts` is in this network."""
    values = hosts.get((network.version, vrf_id), ())
    index = bisect_left(values, network.first)
    return index < len(values) and values[index] <= network.last


def _prefixes_in_use():
    """
    Pks of the prefixes with addresses on interfaces. Reads every assigned IP
    address, so the answer is kept until an address or prefix changes, an
    hour at most (a bulk SQL change doesn't show in `last_updated`).
    """
    IPAddress, Prefix = model_of('ipam.ipaddress'), model_of('ipam.prefix')
    state = []
    for model in (IPAddress, Prefix):
        found = model.objects.aggregate(count=Count('pk'), last=Max('last_updated'))
        state += [str(found['count']), str(found['last'].timestamp() if found['last'] else 0)]
    name = f"netbox_relationships:prefixes_in_use:{'-'.join(state)}"
    pks = cache.get(name)
    if pks is None:
        used = _hosts(IPAddress.objects.filter(assigned_object_id__isnull=False))
        pks = [
            pk for pk, network, vrf_id in Prefix.objects.exclude(status='container').values_list(
                'pk', 'prefix', 'vrf_id')
            if network.size >= 4 and _any_inside(used, network, vrf_id)
        ]
        cache.set(name, pks, CACHE_SECONDS)
    return pks


def undirected_devices(user):
    """(devices whose network links all lack a direction, total)."""
    from .models import EdgeIndex

    Device = model_of('dcim.device')
    device_ct = ContentType.objects.get_for_model(Device)
    cables = EdgeIndex.objects.filter(origin='cables')
    loose, directed = set(), set()
    for source_type, source_id, target_type, target_id, label in cables.values_list(
            'source_type_id', 'source_id', 'target_type_id', 'target_id', 'label'):
        ends = {(source_type, source_id), (target_type, target_id)}
        (loose if label == 'connects to' else directed).update(ends)
    pks = [pk for ct_id, pk in loose - directed if ct_id == device_ct.pk]
    queryset = Device.objects.restrict(user, 'view').filter(Q(pk__in=pks)).select_related('role', 'site')
    return list(queryset.order_by('name')[:LIMIT]), queryset.count()
