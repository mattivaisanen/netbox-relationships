"""Relationship rules: live links for every object that matches a filter."""
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from dcim.models import Device, DeviceRole
from extras.models import Tag

from ..edges import rebuild
from ..models import EdgeIndex, RelationshipRule, RelationshipType, RuleScope, RuleTarget
from .utils import make_devices, make_superuser


class RuleTests(TestCase):

    def setUp(self):
        self.server, self.other, self.dns = make_devices('server', 'other', 'dns')
        self.kiosk = DeviceRole.objects.create(name='Kiosk', slug='kiosk')
        Device.objects.filter(pk=self.server.pk).update(role=self.kiosk)
        # Rule links are worked out when the transaction commits.
        with self.captureOnCommitCallbacks(execute=True):
            self.rule = RelationshipRule.objects.create(
                name='Kiosks need DNS', source_type=ContentType.objects.get_for_model(Device),
                source_filter='role=kiosk', type=RelationshipType.objects.get(slug='depends-on'),
            )
            RuleTarget.objects.create(rule=self.rule, target_type=ContentType.objects.get_for_model(Device),
                                      target_id=self.dns.pk)

    def save_rule(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.rule.save()

    def linked(self):
        return set(EdgeIndex.objects.filter(origin='rule').values_list('source_id', 'target_id'))

    def test_matching_objects_get_the_link(self):
        self.assertEqual(self.linked(), {(self.server.pk, self.dns.pk)})

    def test_an_object_that_starts_matching_gets_it_at_once(self):
        self.other.role = self.kiosk
        self.other.save()
        self.assertIn((self.other.pk, self.dns.pk), self.linked())

    def test_an_object_that_stops_matching_loses_it(self):
        server = Device.objects.get(pk=self.server.pk)
        server.role = DeviceRole.objects.get(slug='server')
        server.save()
        self.assertEqual(self.linked(), set())

    def test_a_tag_filter_follows_tags(self):
        tag = Tag.objects.create(name='Needs DNS', slug='needs-dns')
        self.rule.source_filter = 'tag=needs-dns'
        self.save_rule()
        self.assertEqual(self.linked(), set())
        self.other.tags.add(tag)
        self.assertEqual(self.linked(), {(self.other.pk, self.dns.pk)})

    def test_switched_off_rules_make_no_links(self):
        self.rule.enabled = False
        self.save_rule()
        self.assertEqual(self.linked(), set())

    def test_rebuild_keeps_rule_links(self):
        rebuild()
        self.assertEqual(self.linked(), {(self.server.pk, self.dns.pk)})

    def test_deleting_a_target_drops_its_links(self):
        self.dns.delete()
        self.assertEqual(self.linked(), set())
        self.assertFalse(RuleTarget.objects.exists())

    def test_a_misspelled_filter_is_refused(self):
        self.rule.source_filter = 'rol=kiosk'
        with self.assertRaises(ValidationError):
            self.rule.full_clean()

    def test_a_pasted_list_address_works(self):
        self.rule.source_filter = 'https://netbox.example.com/dcim/devices/?role=kiosk&per_page=50'
        self.rule.full_clean()
        self.save_rule()
        self.assertEqual(self.linked(), {(self.server.pk, self.dns.pk)})


class ScopeTests(TestCase):
    """Scope rows: kinds AND together, objects in one kind OR, excludes win, deletes never widen."""

    def setUp(self):
        from dcim.models import Site
        from virtualization.models import Cluster, ClusterType, VirtualMachine

        (self.dns,) = make_devices('dns')
        self.site = Site.objects.create(name='Branch', slug='branch')
        cluster = Cluster.objects.create(
            name='Branch cluster', type=ClusterType.objects.create(name='Hosts', slug='hosts'), scope=self.site,
        )
        # One VM placed at the site by its cluster only, one elsewhere.
        self.in_cluster = VirtualMachine.objects.create(name='vm-a', cluster=cluster)
        self.elsewhere = VirtualMachine.objects.create(name='vm-b')
        self.vm_type = ContentType.objects.get_for_model(VirtualMachine)
        with self.captureOnCommitCallbacks(execute=True):
            self.rule = RelationshipRule.objects.create(
                name='Branch VMs need DNS', source_type=self.vm_type,
                type=RelationshipType.objects.get(slug='depends-on'),
            )
            RuleTarget.objects.create(rule=self.rule, target_type=ContentType.objects.get_for_model(Device),
                                      target_id=self.dns.pk)
            self.row = RuleScope.objects.create(
                rule=self.rule, object_type=ContentType.objects.get_for_model(self.site), object_id=self.site.pk,
            )

    def sources(self):
        return set(EdgeIndex.objects.filter(origin='rule').values_list('source_id', flat=True))

    def test_a_site_picks_vms_by_their_cluster(self):
        self.assertEqual(self.sources(), {self.in_cluster.pk})

    def test_an_exclude_row_wins(self):
        with self.captureOnCommitCallbacks(execute=True):
            RuleScope.objects.create(rule=self.rule, object_type=self.vm_type, object_id=self.in_cluster.pk,
                                     exclude=True)
        self.assertEqual(self.sources(), set())

    def test_a_deleted_scope_object_narrows_never_widens(self):
        from virtualization.models import VirtualMachine

        with self.captureOnCommitCallbacks(execute=True):
            # The site goes (its cluster and that VM with it); the other VM stays.
            VirtualMachine.objects.filter(pk=self.in_cluster.pk).delete()
            self.in_cluster.cluster.delete()
            self.site.delete()
        self.assertEqual(self.sources(), set())


class ScopePreviewTests(TestCase):
    def preview(self, model):
        return self.client.get(reverse('plugins:netbox_relationships:rule_scope_preview'), {
            'source_type': ContentType.objects.get_for_model(model).pk,
        })

    def test_lists_only_types_a_rule_can_pick(self):
        make_devices('server')
        self.client.force_login(make_superuser())
        self.assertContains(self.preview(Device), 'server')
        response = self.preview(Session)
        self.assertIsNone(response.context['model'])
        self.assertNotContains(response, self.client.session.session_key)
