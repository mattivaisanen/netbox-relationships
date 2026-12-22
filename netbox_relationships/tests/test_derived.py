"""Links worked out from NetBox's own data stay current through signals."""
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase

from ipam.models import VRF, IPAddress, Prefix
from virtualization.models import Cluster, ClusterType, VirtualMachine

from ..derived import IPPrefixProvider
from ..models import EdgeIndex


def derived_targets(obj):
    """(content type id, pk) of everything `obj` needs through derived links."""
    rows = EdgeIndex.objects.filter(
        source_type=ContentType.objects.get_for_model(obj), source_id=obj.pk,
    ).exclude(origin='manual')
    return {(row.target_type_id, row.target_id) for row in rows}


class DerivedLinkTests(TestCase):
    def test_vm_follows_its_cluster(self):
        ctype = ClusterType.objects.create(name='Hypervisor', slug='hypervisor')
        first = Cluster.objects.create(name='first', type=ctype)
        second = Cluster.objects.create(name='second', type=ctype)
        cluster_ct = ContentType.objects.get_for_model(Cluster).pk

        vm = VirtualMachine.objects.create(name='vm', cluster=first)
        self.assertEqual(derived_targets(vm), {(cluster_ct, first.pk)})

        vm.cluster = second
        vm.save()
        self.assertEqual(derived_targets(vm), {(cluster_ct, second.pk)})

    def test_rebuild_finds_the_same_prefixes_as_single_saves(self):
        vrf = VRF.objects.create(name='Lab')
        for prefix, where in (('192.0.2.0/24', None), ('192.0.2.0/28', None), ('192.0.2.0/25', vrf),
                              ('2001:db8::/32', None), ('2001:db8:1::/48', None)):
            Prefix.objects.create(prefix=prefix, vrf=where)
        addresses = [IPAddress.objects.create(address=address, vrf=where) for address, where in (
            ('192.0.2.5/24', None), ('192.0.2.200/24', None), ('192.0.2.5/24', vrf), ('192.0.2.200/24', vrf),
            ('2001:db8:1::5/64', None), ('198.51.100.1/24', None),
        )]
        provider = IPPrefixProvider()
        everything = set(provider.build())
        self.assertEqual(len(everything), 4)
        self.assertEqual(everything, set(provider.build([address.pk for address in addresses])))
