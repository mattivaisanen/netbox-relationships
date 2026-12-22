"""
Links NetBox already knows, worked out from its own data ("edge providers").

Each provider reads one NetBox model (its owner) and returns edges. An edge
always reads source -> target as "source needs target": a VM runs on its
cluster, so a failed cluster takes the VM down. The provider also says how
to refresh: which saved or deleted objects change which owners' edges
(see signals.py), so a change rewrites only the rows it touches.

Each edge has an EdgeSpec: its settings key (PLUGINS_CONFIG 'derived'),
labels, impact and colour. One provider can produce more than one kind:
network cables give "uplinks to", "is a peer of", "connects to" or
"is managed via" (topology.py decides which).
"""
from collections import namedtuple

from django.apps import apps
from django.contrib.contenttypes.models import ContentType

from . import topology
from .choices import ImpactChoices
from .lookups import model_of

EdgeSpec = namedtuple('EdgeSpec', 'key label reverse_label impact symmetric color')

#: (owner pk, source model, source pk, target model, target pk, spec), plus
#: optional redundancy group (edges from one source with the same group back
#: each other up; the source needs `group_min` of them), the number of
#: physical links folded into the edge, a note on where it comes from, the
#: owner's model when it is not the provider's, the hops the link runs
#: through ("<ct>:<pk>", see topology.py) and a status ('' for active).
Edge = namedtuple(
    'Edge',
    'owner_id source_model source_id target_model target_id spec group group_min link_count note '
    'owner_model hops status',
    defaults=('', 1, 1, '', None, (), ''),
)

VM_RUNS_ON = EdgeSpec('vm_cluster', 'runs on', 'hosts', ImpactChoices.HARD, False, '607d8b')
CLUSTER_ON_HOST = EdgeSpec('cluster_hosts', 'runs on', 'hosts', ImpactChoices.HARD, False, '607d8b')
SERVICE_ON = EdgeSpec('service_parent', 'runs on', 'hosts', ImpactChoices.HARD, False, '009688')
CONNECTS = EdgeSpec('cables', 'connects to', 'connects to', ImpactChoices.NONE, True, '9e9e9e')
UPLINK = EdgeSpec('cables', 'uplinks to', 'is the uplink of', ImpactChoices.HARD, False, '2196f3')
PEER = EdgeSpec('cables', 'is a peer of', 'is a peer of', ImpactChoices.NONE, True, '9e9e9e')
MANAGED_VIA = EdgeSpec('management', 'is managed via', 'manages', ImpactChoices.NONE, False, 'c0c0c0')
INSTALLED_IN = EdgeSpec('device_bays', 'is installed in', 'holds', ImpactChoices.HARD, False, '607d8b')
POWERED_BY = EdgeSpec('power', 'is powered by', 'powers', ImpactChoices.HARD, False, 'ff9800')
FED_BY = EdgeSpec('power', 'is fed by', 'feeds', ImpactChoices.HARD, False, 'ff9800')
TERMINATES = EdgeSpec('circuits', 'terminates at', 'is a termination of', ImpactChoices.NONE, False, '9e9e9e')
VC_RUNS_ON = EdgeSpec('virtual_chassis', 'runs on', 'is a member of', ImpactChoices.HARD, False, '607d8b')
CONSISTS_OF = EdgeSpec('logical_parent', 'consists of', 'is part of', ImpactChoices.HARD, False, '9c27b0')
LOCATED_IN = EdgeSpec('placement', 'is located in', 'contains', ImpactChoices.NONE, False, 'c0c0c0')
IN_PREFIX = EdgeSpec('ip_prefix', 'is in', 'contains', ImpactChoices.NONE, False, 'c0c0c0')
IN_VLAN = EdgeSpec('ip_prefix', 'is on', 'carries', ImpactChoices.NONE, False, 'c0c0c0')


class Provider:
    """Base class: one owner model, edges built for a set of owners."""
    #: The model whose objects own the edges ('virtualization.virtualmachine').
    owner = None
    #: Specs this provider can produce.
    specs = ()
    #: True when any change rebuilds all of its edges (see NetworkProvider).
    whole = False

    @property
    def keys(self):
        return {spec.key for spec in self.specs}

    def watched(self):
        """
        [(model label, function)]: saving or deleting an object of that model
        refreshes the owners the function returns for it (a list of pks).
        """
        return [(self.owner, lambda obj: [obj.pk])]

    def owners(self, ids=None):
        queryset = model_of(self.owner).objects.all()
        return queryset if ids is None else queryset.filter(pk__in=ids)

    def build(self, ids=None):
        """Edges of the owners with these pks (all owners when None)."""
        raise NotImplementedError


class VMProvider(Provider):
    """A VM runs on its cluster, and on its device when pinned to one."""
    owner = 'virtualization.virtualmachine'
    specs = (VM_RUNS_ON,)

    def build(self, ids=None):
        vm, cluster, device = 'virtualization.virtualmachine', 'virtualization.cluster', 'dcim.device'
        for pk, cluster_id, device_id in self.owners(ids).values_list('pk', 'cluster_id', 'device_id'):
            if cluster_id:
                yield Edge(pk, vm, pk, cluster, cluster_id, VM_RUNS_ON)
            if device_id:
                yield Edge(pk, vm, pk, device, device_id, VM_RUNS_ON)


class ClusterHostProvider(Provider):
    """
    A cluster runs on each of its devices. The hosts form one redundancy
    group: losing one leaves the cluster at risk, losing all takes it down.
    """
    owner = 'dcim.device'
    specs = (CLUSTER_ON_HOST,)

    def build(self, ids=None):
        for pk, cluster_id in self.owners(ids).filter(cluster__isnull=False).values_list('pk', 'cluster_id'):
            yield Edge(pk, 'virtualization.cluster', cluster_id, 'dcim.device', pk, CLUSTER_ON_HOST, group='hosts')


class ServiceProvider(Provider):
    """A service (port) runs on its device, VM or FHRP group."""
    owner = 'ipam.service'
    specs = (SERVICE_ON,)

    def build(self, ids=None):
        rows = self.owners(ids).values_list('pk', 'parent_object_type_id', 'parent_object_id')
        for pk, parent_type_id, parent_id in rows:
            parent_model = ContentType.objects.get_for_id(parent_type_id).model_class()
            if parent_model is not None:
                yield Edge(pk, 'ipam.service', pk, parent_model._meta.label_lower, parent_id, SERVICE_ON)


_POWER_PORT, _POWER_OUTLET, _POWER_FEED = 'powerport', 'poweroutlet', 'powerfeed'


class PowerCableProvider(Provider):
    """
    Power cables: the device with the power port is powered by the device
    with the outlet (a PDU) or by the power feed. All power supplies of one
    device form the redundancy group "power". Network cables are handled by
    the uplink providers below.
    """
    owner = 'dcim.cable'
    specs = (POWERED_BY,)

    def watched(self):
        # Terminations are saved after their cable, so they trigger the refresh.
        return [
            (self.owner, lambda obj: [obj.pk]),
            ('dcim.cabletermination', lambda obj: [obj.cable_id]),
        ]

    def build(self, ids=None):
        CableTermination = model_of('dcim.cabletermination')
        rows = CableTermination.objects.all()
        if ids is not None:
            rows = rows.filter(cable_id__in=ids)
        ends = {}
        for cable_id, end, type_id, term_id, device_id in rows.values_list(
                'cable_id', 'cable_end', 'termination_type_id', 'termination_id', '_device_id'):
            kind = ContentType.objects.get_for_id(type_id).model
            ends.setdefault(cable_id, {'A': [], 'B': []})[end].append((kind, term_id, device_id))

        def node(kind, term_id, device_id):
            """(model label, pk) of what a cable end belongs to, or None."""
            if kind == _POWER_FEED:
                return 'dcim.powerfeed', term_id
            return ('dcim.device', device_id) if device_id else None

        for cable_id, sides in ends.items():
            seen = set()
            for a in sides['A']:
                for b in sides['B']:
                    kinds = {a[0], b[0]}
                    if _POWER_PORT not in kinds or not kinds & {_POWER_OUTLET, _POWER_FEED}:
                        continue
                    port, supply = (a, b) if a[0] == _POWER_PORT else (b, a)
                    src, tgt = node(*port), node(*supply)
                    if not src or not tgt or src == tgt or (src, tgt) in seen:
                        continue
                    seen.add((src, tgt))
                    yield Edge(cable_id, src[0], src[1], tgt[0], tgt[1], POWERED_BY, group='power')


class PowerFeedProvider(Provider):
    """A power feed is fed by its power panel."""
    owner = 'dcim.powerfeed'
    specs = (FED_BY,)

    def build(self, ids=None):
        for pk, panel_id in self.owners(ids).values_list('pk', 'power_panel_id'):
            yield Edge(pk, 'dcim.powerfeed', pk, 'dcim.powerpanel', panel_id, FED_BY)


class CircuitProvider(Provider):
    """A circuit terminates at a site, location, region or provider network."""
    owner = 'circuits.circuittermination'
    specs = (TERMINATES,)

    def build(self, ids=None):
        rows = self.owners(ids).filter(termination_type__isnull=False)
        for pk, circuit_id, type_id, term_id in rows.values_list(
                'pk', 'circuit_id', 'termination_type_id', 'termination_id'):
            target = ContentType.objects.get_for_id(type_id).model_class()
            if target is not None and term_id:
                yield Edge(pk, 'circuits.circuit', circuit_id, target._meta.label_lower, term_id, TERMINATES)


class VirtualChassisProvider(Provider):
    """
    A virtual chassis (a stack, or a pair of switches acting as one) runs on
    its members. The members form one redundancy group: losing one leaves
    the chassis at risk, losing all takes it down.
    """
    owner = 'dcim.device'
    specs = (VC_RUNS_ON,)

    def build(self, ids=None):
        rows = self.owners(ids).filter(virtual_chassis__isnull=False).values_list('pk', 'virtual_chassis_id')
        for pk, vc_id in rows:
            yield Edge(pk, 'dcim.virtualchassis', vc_id, 'dcim.device', pk, VC_RUNS_ON, group='members')


class NetworkProvider(Provider):
    """
    Network cables, read as whole cable paths (through patch panels,
    circuits and wireless links) for the whole network at once, and turned
    into uplinks, peer links, plain connections or management links by
    topology.py. Direction depends on every gateway and cable in the
    network, so any change rebuilds all network links (once per
    transaction, see signals.py) instead of only the owners that changed.
    """
    owner = 'dcim.device'
    specs = (UPLINK, PEER, CONNECTS, MANAGED_VIA)
    #: Rebuilt as a whole: signals.py schedules refresh_network() instead of refresh().
    whole = True

    def watched(self):
        """
        [(model label, test)]: saving or deleting such an object can add,
        remove or turn around a network link, so all of them are worked out
        again. `test(obj)` is True when the object matters (None: always).
        """
        def tags_that_matter(item):
            # Tags on interfaces (uplink, downlink) and IP addresses (gateway) only.
            return ContentType.objects.get_for_id(item.content_type_id).model in ('interface', 'ipaddress')

        labels = (
            'dcim.cablepath', 'dcim.cable', 'dcim.interface', 'dcim.device', 'dcim.virtualchassis',
            'dcim.consoleport', 'ipam.ipaddress', 'ipam.fhrpgroupassignment', 'wireless.wirelesslink',
        )
        return [(label, None) for label in labels] + [('extras.taggeditem', tags_that_matter)]

    def build(self, ids=None):
        network = topology.Network()
        uplinks = []
        for link, direction in network.directed():
            near, far = link.near, link.far
            common = {
                'link_count': 1, 'note': link.note, 'hops': tuple(link.hops),
                'status': 'planned' if link.planned else '',
            }
            if direction == 'managed':
                yield Edge(near[1], near[0], near[1], far[0], far[1], MANAGED_VIA, owner_model=near[0], **common)
            elif direction == 'needs':
                uplinks.append(Edge(near[1], near[0], near[1], far[0], far[1], UPLINK, group='uplinks',
                                    owner_model=near[0], **common))
            elif direction == 'needed':
                uplinks.append(Edge(far[1], far[0], far[1], near[0], near[1], UPLINK, group='uplinks',
                                    owner_model=far[0], **common))
            else:
                spec = PEER if direction == 'peer' else CONNECTS
                first, second = sorted((near, far), key=topology.node_key)
                if first[0] == topology.CIRCUIT:
                    first, second = second, first  # a circuit owns nothing
                yield Edge(first[1], first[0], first[1], second[0], second[1], spec, owner_model=first[0], **common)
        yield from self._shared_uplinks(network, uplinks)

    @staticmethod
    def _shared_uplinks(network, uplinks):
        """
        Uplink edges, with a stack's uplinks shared by all its members: a
        member whose own uplink is cut still gets out through another
        member's. So each member also gets every other member's uplinks, with
        that member as the first hop, and losing one member (or one uplink)
        leaves the others at risk instead of down.
        """
        device_ct = ContentType.objects.get_for_model(apps.get_model('dcim.device')).pk
        # Every cabled member of each stack, also one with no uplink of its
        # own: it reaches the network only through the other members' uplinks.
        members = {}
        for node, group in network.group_of.items():
            members.setdefault(group, set()).add(node)
        for edge in uplinks:
            yield edge
            node = (edge.source_model, edge.source_id)
            for other in sorted(members.get(network.group(node), set()) - {node}):
                yield edge._replace(
                    owner_id=other[1], source_id=other[1], hops=(f'{device_ct}:{edge.source_id}',) + edge.hops,
                )


class DeviceBayProvider(Provider):
    """A device installed in another device's bay (a blade in its chassis) runs on that device."""
    owner = 'dcim.devicebay'
    specs = (INSTALLED_IN,)

    def build(self, ids=None):
        rows = self.owners(ids).filter(installed_device__isnull=False).values_list(
            'pk', 'device_id', 'installed_device_id')
        for pk, parent_id, child_id in rows:
            yield Edge(pk, 'dcim.device', child_id, 'dcim.device', parent_id, INSTALLED_IN)


class LogicalParentProvider(Provider):
    """A business service (or application) consists of the services inside it."""
    owner = 'netbox_relationships.logicalservice'
    specs = (CONSISTS_OF,)

    def build(self, ids=None):
        label = self.owner
        for pk, parent_id in self.owners(ids).filter(parent__isnull=False).values_list('pk', 'parent_id'):
            yield Edge(pk, label, parent_id, label, pk, CONSISTS_OF)


class PlacementProvider(Provider):
    """A device sits in its rack, or else its location, or else its site."""
    owner = 'dcim.device'
    specs = (LOCATED_IN,)

    def build(self, ids=None):
        for pk, rack_id, location_id, site_id in self.owners(ids).values_list(
                'pk', 'rack_id', 'location_id', 'site_id'):
            if rack_id:
                yield Edge(pk, 'dcim.device', pk, 'dcim.rack', rack_id, LOCATED_IN)
            elif location_id:
                yield Edge(pk, 'dcim.device', pk, 'dcim.location', location_id, LOCATED_IN)
            elif site_id:
                yield Edge(pk, 'dcim.device', pk, 'dcim.site', site_id, LOCATED_IN)


class PrefixVLANProvider(Provider):
    """A prefix is on its VLAN."""
    owner = 'ipam.prefix'
    specs = (IN_VLAN,)

    def build(self, ids=None):
        for pk, vlan_id in self.owners(ids).filter(vlan__isnull=False).values_list('pk', 'vlan_id'):
            yield Edge(pk, 'ipam.prefix', pk, 'ipam.vlan', vlan_id, IN_VLAN)


class IPPrefixProvider(Provider):
    """
    An IP address is in the most specific prefix (same VRF) that contains it.
    Refreshed when the address is saved; a new or changed prefix is picked
    up by the nightly rebuild.
    """
    owner = 'ipam.ipaddress'
    specs = (IN_PREFIX,)

    def build(self, ids=None):
        if ids is None:
            yield from self._build_all()
            return
        Prefix = model_of('ipam.prefix')
        for ip in self.owners(ids).only('pk', 'address', 'vrf_id'):
            prefix_id = Prefix.objects.filter(
                vrf_id=ip.vrf_id, prefix__net_contains_or_equals=str(ip.address.ip),
            ).order_by('-_depth', 'pk').values_list('pk', flat=True).first()
            if prefix_id:
                yield Edge(ip.pk, 'ipam.ipaddress', ip.pk, 'ipam.prefix', prefix_id, IN_PREFIX)

    def _build_all(self):
        """The same for every address, matched in memory: two queries instead of one per address."""
        # {(VRF, IP version): {prefix length: {network as a number: prefix pk}}}
        prefixes = {}
        for pk, network, vrf_id in model_of('ipam.prefix').objects.order_by('pk').values_list(
                'pk', 'prefix', 'vrf_id'):
            lengths = prefixes.setdefault((vrf_id, network.version), {})
            lengths.setdefault(network.prefixlen, {}).setdefault(network.first, pk)
        # Longest first, so the first match is the most specific prefix.
        ordered = {group: sorted(lengths.items(), reverse=True) for group, lengths in prefixes.items()}
        for pk, address, vrf_id in self.owners().values_list('pk', 'address', 'vrf_id').iterator(chunk_size=2000):
            host, bits = int(address.ip), 32 if address.version == 4 else 128
            for length, networks in ordered.get((vrf_id, address.version), ()):
                prefix_id = networks.get(host >> (bits - length) << (bits - length))
                if prefix_id:
                    yield Edge(pk, 'ipam.ipaddress', pk, 'ipam.prefix', prefix_id, IN_PREFIX)
                    break


#: The provider that reads network cables (rebuilt as a whole on any change).
NETWORK = NetworkProvider()

#: Every provider, in the order a rebuild runs them.
PROVIDERS = (
    VMProvider(), ClusterHostProvider(), ServiceProvider(), PowerCableProvider(), PowerFeedProvider(),
    CircuitProvider(), VirtualChassisProvider(), NETWORK, DeviceBayProvider(),
    LogicalParentProvider(), PlacementProvider(), PrefixVLANProvider(), IPPrefixProvider(),
)
