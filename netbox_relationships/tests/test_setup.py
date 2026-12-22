"""Settings, network tiers and the relationship types list."""
from django.conf import settings as django_settings
from django.test import TestCase, override_settings
from django.urls import reverse

from .. import settings
from ..models import NetworkTier
from .utils import make_devices, make_superuser


class SettingsTests(TestCase):
    def test_a_wrong_value_gives_a_warning_and_the_default(self):
        ours = {**django_settings.PLUGINS_CONFIG['netbox_relationships'], 'max_depth': 'deep', 'hidden_nodes': 'show'}
        with override_settings(PLUGINS_CONFIG={**django_settings.PLUGINS_CONFIG, 'netbox_relationships': ours}):
            self.assertEqual(len(settings.check_settings(None)), 2)
            self.assertEqual(settings.get('max_depth'), 8)
            self.assertEqual(settings.get('hidden_nodes'), 'placeholder')
        self.assertEqual(settings.check_settings(None), [])


class ListAndTierTests(TestCase):
    def setUp(self):
        self.client.force_login(make_superuser())

    def test_types_list_counts_relationships(self):
        response = self.client.get(reverse('plugins:netbox_relationships:relationshiptype_list'))
        self.assertNotContains(response, 'Relationship.None')
        self.assertEqual(response.context['table'].rows[0].get_cell_value('relationships'), 0)

    def test_the_api_refuses_a_role_in_two_tiers(self):
        role = make_devices('server')[0].role
        NetworkTier.objects.create(name='Core', slug='core', level=1).roles.add(role)
        response = self.client.post(
            reverse('plugins-api:netbox_relationships-api:networktier-list'),
            {'name': 'Edge', 'slug': 'edge', 'level': 2, 'roles': [role.pk]}, content_type='application/json')
        self.assertContains(response, 'Already in another tier', status_code=400)
