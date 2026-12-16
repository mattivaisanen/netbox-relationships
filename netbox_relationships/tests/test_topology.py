"""
Network links from cable paths: direction from gateways or tiers, hops
through patch panels, and what a failed cable, port or panel takes down.
"""
import copy

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings

from dcim.models import (
    Cable,
    Device,
    DeviceBay,
    DeviceRole,
    DeviceType,
    FrontPort,
    Interface,
    Manufacturer,
    PortMapping,
    RearPort,
    Site,
    VirtualChassis,
)
from extras.models import Tag
from ipam.models import IPAddress

from .. import paths
from ..edges import rebuild, refresh_network
from ..graph import key
from ..impact import analyse
from ..models import EdgeIndex, NetworkTier
from .utils import make_superuser


def configured(**values):
    """PLUGINS_CONFIG with these plugin settings changed."""
    config = copy.deepcopy(settings.PLUGINS_CONFIG)
    plugin = config.setdefault('netbox_relationships', {})
    for name, value in values.items():
        if name == 'derived':
            plugin.setdefault('derived', {}).update(value)
        else:
            plugin[name] = value
    return config


def node(obj):
    return ContentType.objects.get_for_model(obj).pk, obj.pk


class NetworkTestCase(TestCase):
    """
    A router holding the gateway, a core switch below it, an access switch
    with two uplinks to the core that both run through one trunk between
    two patch panels, and a server on the access switch.
    """

    def setUp(self):
        self.site = Site.objects.create(name='Site one', slug='site-one')
        maker = Manufacturer.objects.create(name='Maker', slug='maker')
        self.box = DeviceType.objects.create(manufacturer=maker, model='Box', slug='box')
        self.role = {
            slug: DeviceRole.objects.create(name=slug, slug=slug)
            for slug in ('router', 'core', 'access', 'server', 'patch')
        }
        self.router = self.device('router', 'router')
        self.core = self.device('core', 'core')
        self.access = self.device('access', 'access')
        self.server = self.device('server', 'server')
        self.panel_a, self.panel_b = self.device('panel-a', 'patch'), self.device('panel-b', 'patch')

        # Two panels joined by one trunk carrying two positions.
        rear_a = RearPort.objects.create(device=self.panel_a, name='R1', type='lc', positions=2)
        rear_b = RearPort.objects.create(device=self.panel_b, name='R1', type='lc', positions=2)
        fronts = {}
        for panel, rear in ((self.panel_a, rear_a), (self.panel_b, rear_b)):
            for position in (1, 2):
                front = FrontPort.objects.create(device=panel, name=f'F{position}', type='lc')
                PortMapping.objects.create(device=panel, front_port=front, rear_port=rear, front_port_position=1,
                                           rear_port_position=position)
                fronts[(panel.pk, position)] = front
        self.trunk = self.cable([rear_a], [rear_b])

        self.router_down = self.port(self.router, 'down')
        self.cable([self.port(self.core, 'up')], [self.router_down])
        self.patch1 = self.cable([self.port(self.access, 'up1')], [fronts[(self.panel_a.pk, 1)]])
        self.cable([fronts[(self.panel_b.pk, 1)]], [self.port(self.core, 'down1')])
        self.cable([self.port(self.access, 'up2')], [fronts[(self.panel_a.pk, 2)]])
        self.cable([fronts[(self.panel_b.pk, 2)]], [self.port(self.core, 'down2')])
        self.cable([self.port(self.server, 'eth0')], [self.port(self.access, 'port1')])

        self.gateway = IPAddress.objects.create(address='10.0.0.1/24', assigned_object=self.router_down)
        self.tag = Tag.objects.create(name='gateway', slug='gateway')
        self.user = make_superuser()

    def device(self, name, role):
        return Device.objects.create(name=name, site=self.site, device_type=self.box, role=self.role[role])

    def port(self, device, name, **fields):
        return Interface.objects.create(device=device, name=name, type='10gbase-x-sfpp', **fields)

    def cable(self, a, b, **fields):
        cable = Cable(a_terminations=a, b_terminations=b, **fields)
        cable.save()
        return cable

    def mark_gateway(self):
        self.gateway.tags.add(self.tag)
        refresh_network()

    def links(self, source, target):
        return EdgeIndex.objects.filter(
            origin='cables', source_type=ContentType.objects.get_for_model(source), source_id=source.pk,
            target_type=ContentType.objects.get_for_model(target), target_id=target.pk,
        )


class GatewayDirectionTests(NetworkTestCase):

    def test_without_a_gateway_or_tiers_cables_only_connect(self):
        rebuild()
        self.assertFalse(EdgeIndex.objects.filter(origin='cables', label='uplinks to').exists())
        self.assertTrue(EdgeIndex.objects.filter(origin='cables', label='connects to').exists())

    def test_links_point_toward_the_gateway(self):
        self.mark_gateway()
        self.assertEqual(self.links(self.core, self.router).get().label, 'uplinks to')
        self.assertEqual(self.links(self.access, self.core).count(), 2)  # one per cable path
        self.assertEqual(self.links(self.server, self.access).get().group, 'uplinks')

    def test_an_fhrp_role_marks_a_gateway_without_a_tag(self):
        self.gateway.role = 'vrrp'
        self.gateway.save()
        refresh_network()
        self.assertTrue(self.links(self.core, self.router).exists())

    def test_tiers_win_over_distance(self):
        # Tiers that say the opposite: the core above the router.
        tier = NetworkTier.objects.create(name='Top', slug='top', level=1)
        tier.roles.add(self.role['core'])
        low = NetworkTier.objects.create(name='Low', slug='low', level=2)
        low.roles.add(self.role['router'])
        self.mark_gateway()
        self.assertTrue(self.links(self.router, self.core).exists())

    def test_uplink_tag_wins_over_everything(self):
        Tag.objects.create(name='uplink', slug='uplink')
        self.router_down.tags.add(Tag.objects.get(slug='uplink'))
        self.mark_gateway()
        self.assertTrue(self.links(self.router, self.core).exists())

    def test_hops_include_the_trunk_and_both_panels(self):
        self.mark_gateway()
        hops = set()
        for row in self.links(self.access, self.core):
            hops |= set(row.hops)
        for obj in (self.trunk, self.patch1, self.panel_a, self.panel_b):
            self.assertIn(key(*node(obj)), hops)

    def test_disabled_interfaces_make_no_link(self):
        Interface.objects.filter(device=self.server).update(enabled=False)
        self.mark_gateway()
        self.assertFalse(self.links(self.server, self.access).exists())

    def test_a_planned_cable_makes_a_planned_link(self):
        Cable.objects.filter(pk=self.trunk.pk).update(status='planned')
        self.mark_gateway()
        self.assertEqual({row.status for row in self.links(self.access, self.core)}, {'planned'})

    def test_refresh_writes_only_the_difference(self):
        self.mark_gateway()
        self.assertEqual(refresh_network(), (0, 0))


class CablingImpactTests(NetworkTestCase):

    def setUp(self):
        super().setUp()
        self.mark_gateway()

    def state_of(self, result, obj):
        wanted = key(*node(obj))
        return next((entry['state'] for entry in result['affected'] if entry['id'] == wanted), None)

    def test_a_cut_trunk_takes_down_everything_behind_it(self):
        result = analyse(self.user, [node(self.trunk)])
        self.assertEqual(self.state_of(result, self.access), 'down')
        self.assertEqual(self.state_of(result, self.server), 'down')
        self.assertIsNone(self.state_of(result, self.core))

    def test_one_cut_patch_cable_leaves_the_switch_at_risk(self):
        result = analyse(self.user, [node(self.patch1)])
        self.assertEqual(self.state_of(result, self.access), 'at_risk')

    def test_a_failed_panel_fails_every_path_through_it(self):
        result = analyse(self.user, [node(self.panel_a)])
        self.assertEqual(self.state_of(result, self.access), 'down')

    def test_shared_trunk_is_reported_as_shared_cabling(self):
        result = paths.analyse(self.user, node(self.access))
        shared = {entry['id'] for entry in result['shared_cabling']}
        self.assertIn(key(*node(self.trunk)), shared)
        self.assertNotIn(key(*node(self.patch1)), shared)


class ChassisAndBayTests(NetworkTestCase):

    def test_stack_members_keep_their_own_links(self):
        pair = VirtualChassis.objects.create(name='core-pair')
        second = self.device('core-2', 'core')
        Device.objects.filter(pk=self.core.pk).update(virtual_chassis=pair, vc_position=1)
        Device.objects.filter(pk=second.pk).update(virtual_chassis=pair, vc_position=2)
        # The second member has its own uplink to the router.
        self.cable([self.port(second, 'up')], [self.port(self.router, 'down2')])
        self.mark_gateway()
        device = ContentType.objects.get_for_model(Device)
        rows = EdgeIndex.objects.filter(origin='cables', source_type=device, source_id=self.access.pk)
        # The access switch hangs on the member it is cabled to, not on the chassis.
        self.assertEqual({(row.target_type.model, row.target_id) for row in rows}, {('device', self.core.pk)})
        # Each member can get out through the other's uplink: losing one member leaves the other at risk.
        result = analyse(None, [node(second)])
        states = {entry['id']: entry['state'] for entry in result['affected']}
        self.assertEqual(states.get(f'{device.pk}:{self.core.pk}'), 'at_risk')

    def test_a_member_without_uplinks_needs_the_other_members(self):
        pair = VirtualChassis.objects.create(name='core-pair')
        second = self.device('core-2', 'core')
        Device.objects.filter(pk=self.core.pk).update(virtual_chassis=pair, vc_position=1)
        Device.objects.filter(pk=second.pk).update(virtual_chassis=pair, vc_position=2)
        # Only the first member has an uplink; a switch hangs on the second one.
        hanging = self.device('access-2', 'access')
        self.cable([self.port(hanging, 'up')], [self.port(second, 'down')])
        self.mark_gateway()
        states = {entry['id']: entry['state'] for entry in analyse(None, [node(self.core)])['affected']}
        self.assertEqual(states.get(key(*node(second))), 'down')
        self.assertEqual(states.get(key(*node(hanging))), 'down')
        # Failing the stack itself fails every member.
        states = {entry['id']: entry['state'] for entry in analyse(None, [node(pair)])['affected']}
        self.assertEqual(states.get(key(*node(self.access))), 'down')

    def test_a_device_in_a_bay_runs_on_its_parent(self):
        self.box.subdevice_role = 'parent'
        self.box.save()
        bay = DeviceBay.objects.create(device=self.core, name='Bay 1')
        child_type = DeviceType.objects.create(manufacturer=self.box.manufacturer, model='Blade', slug='blade',
                                               u_height=0, subdevice_role='child')
        blade = Device.objects.create(name='blade', site=self.site, device_type=child_type, role=self.role['server'])
        bay.installed_device = blade
        bay.save()
        row = EdgeIndex.objects.get(origin='device_bays')
        self.assertEqual((row.source_id, row.target_id), (blade.pk, self.core.pk))


class ManagementTests(NetworkTestCase):

    def test_management_ports_make_no_uplinks(self):
        mgmt = self.port(self.server, 'mgmt', mgmt_only=True)
        self.cable([mgmt], [self.port(self.core, 'oob')])
        self.mark_gateway()
        self.assertFalse(self.links(self.server, self.core).exists())

    @override_settings(PLUGINS_CONFIG=configured(derived={'management': True}))
    def test_management_links_when_switched_on(self):
        mgmt = self.port(self.server, 'mgmt', mgmt_only=True)
        self.cable([mgmt], [self.port(self.core, 'oob')])
        self.mark_gateway()
        row = EdgeIndex.objects.get(origin='management')
        self.assertEqual((row.source_id, row.target_id, row.impact), (self.server.pk, self.core.pk, 'none'))
