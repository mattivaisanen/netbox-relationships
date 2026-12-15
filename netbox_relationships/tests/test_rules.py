"""Relationship rules: live links for every object that matches a filter."""
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase

from dcim.models import Device, DeviceRole
from extras.models import Tag

from ..edges import rebuild
from ..models import EdgeIndex, RelationshipRule, RelationshipType, RuleTarget
from .utils import make_devices


class RuleTests(TestCase):

    def setUp(self):
        self.server, self.other, self.dns = make_devices('server', 'other', 'dns')
        self.kiosk = DeviceRole.objects.create(name='Kiosk', slug='kiosk')
        Device.objects.filter(pk=self.server.pk).update(role=self.kiosk)
        self.rule = RelationshipRule.objects.create(
            name='Kiosks need DNS', source_type=ContentType.objects.get_for_model(Device),
            source_filter='role=kiosk', type=RelationshipType.objects.get(slug='depends-on'),
        )
        RuleTarget.objects.create(rule=self.rule, target_type=ContentType.objects.get_for_model(Device),
                                  target_id=self.dns.pk)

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
        self.rule.save()
        self.assertEqual(self.linked(), set())
        self.other.tags.add(tag)
        self.assertEqual(self.linked(), {(self.other.pk, self.dns.pk)})

    def test_switched_off_rules_make_no_links(self):
        self.rule.enabled = False
        self.rule.save()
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
        self.rule.save()
        self.assertEqual(self.linked(), {(self.server.pk, self.dns.pk)})
