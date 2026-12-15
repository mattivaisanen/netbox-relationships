"""
Gateways: the devices that hold the default gateway address of a prefix.

They anchor the network: a cable link points toward whichever end is
fewer cable hops from a gateway device (see topology.py). A gateway
address is found, in this order:

1. an IP address with the gateway tag (`gateway_tag` setting, default
   "gateway");
2. an IP address with the role "gateway" (an admin can add that role to
   NetBox's IP address roles with FIELD_CHOICES), or a first-hop
   redundancy role (VIP, VRRP, HSRP, GLBP, CARP), or one assigned to an
   FHRP group: every member of the group is a gateway;
3. with the `gateway_position` setting ("first" or "last"), the first or
   last usable address of each prefix, when it exists in NetBox.

An address on a VM interface (a virtual firewall) counts for the VM's
host devices: its pinned device, else every device of its cluster.
"""
from collections import defaultdict

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q

from . import settings

DEVICE, CHASSIS = 'dcim.device', 'dcim.virtualchassis'

#: IP address roles that mark a first-hop (gateway) address.
GATEWAY_ROLES = ('gateway', 'vip', 'vrrp', 'hsrp', 'glbp', 'carp')


def _model(label):
    return apps.get_model(label)


def _ct_id(label):
    app_label, model_name = label.split('.')
    return ContentType.objects.get_by_natural_key(app_label, model_name).pk


def tag_slug():
    return settings.get('gateway_tag') or 'gateway'


def _position_addresses():
    """Host addresses ("10.0.0.1") at the configured position of every prefix, by VRF."""
    position = settings.get('gateway_position')
    if position not in ('first', 'last'):
        return {}
    found = defaultdict(set)
    Prefix = _model('ipam.prefix')
    for prefix, vrf_id in Prefix.objects.exclude(status='container').values_list('prefix', 'vrf_id'):
        size = prefix.size
        if size < 4:
            continue  # /31, /32 and the like have no gateway convention.
        if position == 'first':
            host = prefix.network + 1
        elif prefix.version == 4:
            host = prefix.broadcast - 1
        else:
            host = prefix[-1]
        found[vrf_id].add(str(host))
    return found


def gateway_addresses():
    """The IP addresses that are gateways, as a queryset."""
    IPAddress = _model('ipam.ipaddress')
    condition = (
        Q(tags__slug=tag_slug()) | Q(role__in=GATEWAY_ROLES)
        | Q(assigned_object_type_id=_ct_id('ipam.fhrpgroup'))
    )
    by_position = _position_addresses()
    pks = set(IPAddress.objects.filter(condition).values_list('pk', flat=True))
    if by_position:
        # Compare host parts in Python: one query whatever the number of prefixes.
        for pk, address, vrf_id in IPAddress.objects.filter(assigned_object_id__isnull=False).values_list(
                'pk', 'address', 'vrf_id'):
            if str(address.ip) in by_position.get(vrf_id, ()):
                pks.add(pk)
    return IPAddress.objects.filter(pk__in=pks)


def _vm_hosts(vm_ids):
    """{vm pk: [device pks]}: a VM's pinned device, else its cluster's devices."""
    VirtualMachine, Device = _model('virtualization.virtualmachine'), _model(DEVICE)
    hosts = defaultdict(list)
    rows = list(VirtualMachine.objects.filter(pk__in=vm_ids).values_list('pk', 'device_id', 'cluster_id'))
    cluster_devices = defaultdict(list)
    for pk, cluster_id in Device.objects.filter(
            cluster_id__in={c for _vm, _d, c in rows if c}).values_list('pk', 'cluster_id'):
        cluster_devices[cluster_id].append(pk)
    for vm_id, device_id, cluster_id in rows:
        hosts[vm_id] = [device_id] if device_id else cluster_devices.get(cluster_id, [])
    return hosts


def gateway_devices(addresses=None):
    """{device pk: {ip address pks}} of every device that holds a gateway address."""
    addresses = gateway_addresses() if addresses is None else addresses
    interface_ct, vminterface_ct = _ct_id('dcim.interface'), _ct_id('virtualization.vminterface')
    fhrp_ct = _ct_id('ipam.fhrpgroup')
    Interface, VMInterface = _model('dcim.interface'), _model('virtualization.vminterface')
    Assignment = _model('ipam.fhrpgroupassignment')

    # Interfaces (device or VM) behind each address.
    interfaces, vm_interfaces = defaultdict(set), defaultdict(set)
    groups = defaultdict(set)
    for pk, type_id, object_id in addresses.values_list('pk', 'assigned_object_type_id', 'assigned_object_id'):
        if type_id == interface_ct:
            interfaces[object_id].add(pk)
        elif type_id == vminterface_ct:
            vm_interfaces[object_id].add(pk)
        elif type_id == fhrp_ct:
            groups[object_id].add(pk)
    for group_id, type_id, object_id in Assignment.objects.filter(group_id__in=groups).values_list(
            'group_id', 'interface_type_id', 'interface_id'):
        target = interfaces if type_id == interface_ct else vm_interfaces if type_id == vminterface_ct else None
        if target is not None:
            target[object_id] |= groups[group_id]

    found = defaultdict(set)
    for interface_id, device_id in Interface.objects.filter(pk__in=interfaces).values_list('pk', 'device_id'):
        found[device_id] |= interfaces[interface_id]
    vm_of = dict(VMInterface.objects.filter(pk__in=vm_interfaces).values_list('pk', 'virtual_machine_id'))
    hosts = _vm_hosts(set(vm_of.values()))
    for interface_id, vm_id in vm_of.items():
        for device_id in hosts.get(vm_id, ()):
            found[device_id] |= vm_interfaces[interface_id]
    return found


def anchor_nodes():
    """The network nodes (device, or its virtual chassis) that hold a gateway address."""
    Device = _model(DEVICE)
    nodes = set()
    for pk, vc_id in Device.objects.filter(pk__in=gateway_devices()).values_list('pk', 'virtual_chassis_id'):
        nodes.add((CHASSIS, vc_id) if vc_id else (DEVICE, pk))
    return nodes
