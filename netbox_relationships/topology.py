"""
Network links worked out from cable paths, for the whole network at once.

NetBox stores a traced cable path (CablePath) for every interface: every
hop from the interface to the far end, through patch panels (front and
rear ports), circuits and wireless links. This module reads those paths:

- A node is a device (each member of a stack or switch pair is its own
  node, so losing one member shows what hangs on that member), or a
  circuit when only one of its ends is cabled. For direction, the members
  of a virtual chassis count as one switch: they share one distance from
  the gateway and one tier, and cables between members make no link.
- Each path between two enabled interfaces gives one link, with its hops:
  every cable, front and rear port, patch panel, circuit and wireless link
  on the path, and the interfaces at both ends. Several cables between the
  same two nodes (a LAG, parallel links) stay separate links in one
  redundancy group, so losing one leaves the node at risk, not down.
- Direction: the end that is fewer cable hops from a gateway device (see
  gateways.py) is upstream. A component of the network with no gateway
  counts from the devices that hold a circuit. Network tiers (device
  roles), when set, win over distance; `uplink` / `downlink` interface
  tags win over both. A link between nodes at the same distance (or the
  same tier) is a peer link; with no way to tell, a plain connection.
- Management-only interfaces and console ports give "is managed via"
  links, with no impact (the `management` derived kind, off by default).
- A link whose cables are all connected (or decommissioning) is active; a
  planned cable anywhere on the path makes it planned. Disabled interfaces
  and incomplete paths give no link (see gaps.py).
"""
from collections import defaultdict, deque
from dataclasses import dataclass, field

from django.apps import apps
from django.contrib.contenttypes.models import ContentType

from . import gateways, settings

DEVICE, CHASSIS, CIRCUIT = 'dcim.device', 'dcim.virtualchassis', 'circuits.circuit'

#: Tier given to circuits: above the first configured tier.
CIRCUIT_TIER = -1

#: Pass-through ports: their device (a patch panel) is a hop of the path.
PANEL_PORTS = ('dcim.frontport', 'dcim.rearport')


def _model(label):
    return apps.get_model(label)


def _ct_id(label):
    app_label, model_name = label.split('.')
    return ContentType.objects.get_by_natural_key(app_label, model_name).pk


def tiers():
    """
    {role slug: tier number}, 0 at the top. Network tiers made in the UI
    win; without any, the `network_tiers` setting is used. Empty when
    neither is set.
    """
    NetworkTier = _model('netbox_relationships.networktier')
    rows = NetworkTier.objects.order_by('level').values_list('level', 'roles__slug')
    if rows.exists():
        levels = sorted({level for level, _slug in rows})
        number = {level: i for i, level in enumerate(levels)}
        return {slug: number[level] for level, slug in rows if slug}
    found = {}
    for number, entry in enumerate(settings.get('network_tiers') or []):
        for slug in ([entry] if isinstance(entry, str) else entry):
            found.setdefault(str(slug), number)
    return found


def tag_slugs():
    """(uplink tag slug, downlink tag slug) for interface overrides."""
    return settings.get('uplink_tag') or 'uplink', settings.get('downlink_tag') or 'downlink'


def node_key(node):
    """Sort key for a node, so exactly one end owns a peer link."""
    return _ct_id(node[0]), node[1]


def _reach(graph, starts):
    """Every node connected to `starts` in `graph` ({node: {neighbours}})."""
    found, queue = set(starts), deque(starts)
    while queue:
        for other in graph[queue.popleft()]:
            if other not in found:
                found.add(other)
                queue.append(other)
    return found


def _spread(graph, distance, starts):
    """Breadth-first from `starts` (in order of distance), filling in distance for nodes without one."""
    queue = deque(starts)
    while queue:
        node = queue.popleft()
        for other in graph[node]:
            if other not in distance:
                distance[other] = distance[node] + 1
                queue.append(other)


@dataclass
class Link:
    """One cable path between two nodes, seen from its near end."""
    near: tuple
    far: tuple
    near_name: str
    far_name: str
    hops: list = field(default_factory=list)
    planned: bool = False
    #: Interface tags at each end: 'uplink' / 'downlink' slugs.
    near_tags: set = field(default_factory=set)
    far_tags: set = field(default_factory=set)
    #: True for management-only interfaces and console ports.
    management: bool = False

    @property
    def note(self):
        return f'{self.near_name} → {self.far_name}' if self.far_name else self.near_name


class Network:
    """Every cable link in NetBox, read in a few queries and directed in memory."""

    def __init__(self):
        self.tier_of_role = tiers()
        self.endpoints = bool(self.tier_of_role) and settings.get('tier_endpoints') is not False
        self.links = []
        self.roles = {}       # group -> role slug
        self.distance = {}    # group -> cable hops from the nearest gateway
        self.group_of = {}    # device node -> its virtual chassis node, for members

    # -- reading NetBox ------------------------------------------------------

    def group(self, node):
        """The node that stands for `node` in direction: its virtual chassis, or itself."""
        return self.group_of.get(node, node)

    def _nodes_of_devices(self, device_ids):
        """
        {device pk: node}; fills self.group_of for chassis members and
        self.roles per group (a chassis takes its highest-tier member's role).
        """
        Device = _model(DEVICE)
        found = {}
        for pk, vc_id, role in Device.objects.filter(pk__in=device_ids).values_list(
                'pk', 'virtual_chassis_id', 'role__slug'):
            node = (DEVICE, pk)
            found[pk] = node
            if vc_id:
                self.group_of[node] = (CHASSIS, vc_id)
            group = self.group(node)
            current = self.roles.get(group)
            if current is None or (self._tier_of(role) is not None and (
                    self._tier_of(current) is None or self._tier_of(role) < self._tier_of(current))):
                self.roles[group] = role
        return found

    def _paths(self, path_ids):
        """{path pk: path} of complete paths: lists of "<ct>:<pk>" per step."""
        CablePath = _model('dcim.cablepath')
        return dict(CablePath.objects.filter(pk__in=path_ids, is_complete=True).values_list('pk', 'path'))

    def _hop_extras(self, paths):
        """
        Panels and circuits behind the ports on these paths, and the status
        of every cable: ({port or termination node: extra node}, {cable pk: status}).
        """
        front, rear = _ct_id('dcim.frontport'), _ct_id('dcim.rearport')
        term, cable_ct = _ct_id('circuits.circuittermination'), _ct_id('dcim.cable')
        device_ct, circuit_ct = _ct_id(DEVICE), _ct_id(CIRCUIT)
        wanted = defaultdict(set)
        for path in paths.values():
            for step in path:
                for node in step:
                    ct_id, pk = (int(part) for part in node.split(':'))
                    if ct_id in (front, rear, term, cable_ct):
                        wanted[ct_id].add(pk)
        extra = {}
        for ct_id, model in ((front, 'dcim.frontport'), (rear, 'dcim.rearport')):
            for pk, device_id in _model(model).objects.filter(pk__in=wanted[ct_id]).values_list('pk', 'device_id'):
                extra[f'{ct_id}:{pk}'] = f'{device_ct}:{device_id}'
        for pk, circuit_id in _model('circuits.circuittermination').objects.filter(
                pk__in=wanted[term]).values_list('pk', 'circuit_id'):
            extra[f'{term}:{pk}'] = f'{circuit_ct}:{circuit_id}'
        status = dict(_model('dcim.cable').objects.filter(pk__in=wanted[cable_ct]).values_list('pk', 'status'))
        return extra, status, cable_ct

    def _hops(self, path, far_node, extra):
        """Every hop of `path` that matters to the link ending at `far_node` (the other far ends left out)."""
        hops = []
        last = len(path) - 1
        for index, step in enumerate(path):
            for node in step:
                if index == last and len(step) > 1 and node != far_node:
                    continue
                hops.append(node)
                if node in extra and extra[node] not in hops:
                    hops.append(extra[node])
        return hops

    def collect(self):
        """Read every interface and console path into self.links."""
        Interface = _model('dcim.interface')
        interface_ct, term_ct = _ct_id('dcim.interface'), _ct_id('circuits.circuittermination')
        up_tag, down_tag = tag_slugs()
        manage = settings.derived_enabled('management')

        rows = list(Interface.objects.filter(_path__isnull=False).values_list(
            'pk', 'device_id', '_path_id', 'enabled', 'mgmt_only', 'name'))
        info = {pk: (device_id, enabled, mgmt, name) for pk, device_id, _p, enabled, mgmt, name in rows}
        paths = self._paths({path_id for _pk, _d, path_id, *_rest in rows})
        extra, cable_status, cable_ct = self._hop_extras(paths)

        # Far circuit terminations: the circuit is the node.
        far_terms = set()
        for path in paths.values():
            for node in path[-1] if path else ():
                ct_id, pk = (int(part) for part in node.split(':'))
                if ct_id == term_ct:
                    far_terms.add(pk)
        circuit_of = dict(_model('circuits.circuittermination').objects.filter(
            pk__in=far_terms).values_list('pk', 'circuit_id'))

        tagged = defaultdict(set)
        for pk, slug in Interface.objects.filter(
                _path__isnull=False, tags__slug__in=(up_tag, down_tag)).values_list('pk', 'tags__slug'):
            tagged[pk].add(slug)

        node_of = self._nodes_of_devices({device_id for device_id, *_rest in info.values()})
        seen = set()
        for pk, device_id, path_id, enabled, mgmt, name in rows:
            path = paths.get(path_id)
            if not path or not enabled:
                continue
            near = node_of[device_id]
            for far_key in path[-1]:
                ct_id, far_pk = (int(part) for part in far_key.split(':'))
                if ct_id == interface_ct and far_pk in info:
                    far_device, far_enabled, far_mgmt, far_name = info[far_pk]
                    if not far_enabled:
                        continue
                    far = node_of[far_device]
                    pair = frozenset((pk, far_pk))
                    if pair in seen:
                        continue  # the same cable path, already read from its other end
                    seen.add(pair)
                    is_mgmt = mgmt or far_mgmt
                elif ct_id == term_ct and far_pk in circuit_of:
                    far, far_name, is_mgmt = (CIRCUIT, circuit_of[far_pk]), '', mgmt
                else:
                    continue
                if self.group(far) == self.group(near) or (is_mgmt and not manage):
                    continue  # a cable inside one stack, or management links switched off
                near_node, near_name, near_pk = near, name, pk
                if ct_id == interface_ct and far_mgmt and not mgmt:
                    # The device with the management port is the one managed: it is the near end.
                    near_node, far, near_name, far_name, near_pk, far_pk = far, near, far_name, name, far_pk, pk
                hops = self._hops(path, far_key, extra)
                planned = any(
                    cable_status.get(int(hop.split(':')[1])) == 'planned'
                    for hop in hops if hop.startswith(f'{cable_ct}:')
                )
                self.links.append(Link(
                    near=near_node, far=far, near_name=near_name, far_name=far_name, hops=hops, planned=planned,
                    near_tags=tagged[near_pk] & {up_tag, down_tag},
                    far_tags=tagged[far_pk] & {up_tag, down_tag} if ct_id == interface_ct else set(),
                    management=is_mgmt,
                ))
        if manage:
            self._collect_console(extra)
        return self.links

    def _collect_console(self, extra):
        """Console ports cabled to a console server: the device is managed via the server."""
        ConsolePort = _model('dcim.consoleport')
        server_ct = _ct_id('dcim.consoleserverport')
        rows = list(ConsolePort.objects.filter(_path__isnull=False).values_list('pk', 'device_id', '_path_id', 'name'))
        paths = self._paths({path_id for _pk, _d, path_id, _n in rows})
        more_extra, _status, _cable_ct = self._hop_extras(paths)
        extra = {**extra, **more_extra}
        far_ports = {}
        for path in paths.values():
            for node in path[-1]:
                ct_id, pk = (int(part) for part in node.split(':'))
                if ct_id == server_ct:
                    far_ports[pk] = node
        server_info = {
            pk: (device_id, name) for pk, device_id, name in
            _model('dcim.consoleserverport').objects.filter(pk__in=far_ports).values_list('pk', 'device_id', 'name')
        }
        node_of = self._nodes_of_devices(
            {d for _pk, d, _p, _n in rows} | {d for d, _n in server_info.values()})
        for _pk, device_id, path_id, name in rows:
            for far_key in paths.get(path_id, [[]])[-1]:
                ct_id, far_pk = (int(part) for part in far_key.split(':'))
                if ct_id != server_ct or far_pk not in server_info:
                    continue
                far_device, far_name = server_info[far_pk]
                if self.group(node_of[far_device]) == self.group(node_of[device_id]):
                    continue
                self.links.append(Link(
                    near=node_of[device_id], far=node_of[far_device], near_name=name, far_name=far_name,
                    hops=self._hops(paths[path_id], far_key, extra), management=True,
                ))

    # -- deciding direction --------------------------------------------------

    def measure(self):
        """
        Cable hops from the nearest gateway device to every node
        (self.distance), over active links. Nodes reached only through
        planned cables get a distance too, counted after the active ones,
        so a planned link still shows which way it will point.
        """
        # Measured between groups: a stack is one switch here.
        active, everything = defaultdict(set), defaultdict(set)
        circuit_nodes = set()
        for link in self.links:
            if link.management:
                continue
            near, far = self.group(link.near), self.group(link.far)
            if link.far[0] == CIRCUIT:
                circuit_nodes.add(near)
                continue
            for graph in ((everything, active) if not link.planned else (everything,)):
                graph[near].add(far)
                graph[far].add(near)
        anchors = gateways.anchor_nodes() & (set(everything) | circuit_nodes)
        distance = {}
        # Each connected part of the network starts from its gateways, or else from its circuits.
        for start in list(everything) + list(circuit_nodes):
            if start in distance:
                continue
            part = _reach(everything, [start])
            seeds = (part & anchors) or (part & circuit_nodes)
            for seed in seeds:
                distance[seed] = 0
            _spread(active, distance, seeds)
            # Then whatever only planned cables reach, from the nearest node already counted.
            _spread(everything, distance, sorted((n for n in part if n in distance), key=distance.get))
        self.distance = distance
        return distance

    def _tier_of(self, role):
        if role is None:
            return None
        if role in self.tier_of_role:
            return self.tier_of_role[role]
        return len(self.tier_of_role) if self.endpoints else None

    def _explicit_tier(self, node):
        if node[0] == CIRCUIT:
            return CIRCUIT_TIER if self.tier_of_role else None
        return self.tier_of_role.get(self.roles.get(self.group(node)))

    def direction(self, link):
        """
        'needs' (near needs far), 'needed' (far needs near), 'peer' (same
        level) or 'connects' (no way to tell).
        """
        up, down = tag_slugs()
        if up in link.near_tags or down in link.far_tags:
            return 'needs'
        if down in link.near_tags or up in link.far_tags:
            return 'needed'
        if link.far[0] == CIRCUIT:
            return 'needs'  # a circuit is the way out of the network
        # Tiers, when both ends are in one, are an explicit override.
        mine, theirs = self._explicit_tier(link.near), self._explicit_tier(link.far)
        if mine is not None and theirs is not None:
            return 'peer' if mine == theirs else ('needs' if mine > theirs else 'needed')
        # Distance from a gateway.
        mine, theirs = self.distance.get(self.group(link.near)), self.distance.get(self.group(link.far))
        if mine is not None and theirs is not None:
            return 'peer' if mine == theirs else ('needs' if mine > theirs else 'needed')
        # Tiers with endpoints below the last tier.
        mine, theirs = (self._tier_of(self.roles.get(self.group(link.near))),
                        self._tier_of(self.roles.get(self.group(link.far))))
        if mine is not None and theirs is not None:
            return 'peer' if mine == theirs else ('needs' if mine > theirs else 'needed')
        return 'connects'

    def directed(self):
        """[(link, direction)] for every link, reading NetBox once."""
        self.collect()
        self.measure()
        return [(link, 'managed' if link.management else self.direction(link)) for link in self.links]
