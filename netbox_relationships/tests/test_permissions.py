"""What a user with limited permissions sees and may do."""
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse

from core.models import ObjectType
from dcim.models import Device
from users.models import ObjectPermission, User

from ..models import LogicalService, Relationship, RelationshipType
from .utils import make_devices, needs


def url(name, *args):
    return reverse(f'plugins:netbox_relationships:{name}', args=args)


class LimitedUserTests(TestCase):
    """A user who sees the devices named "open-..." and low criticality relationships only."""

    def setUp(self):
        self.app, self.db, self.secret = make_devices('open-app', 'open-db', 'secret-db')
        self.shown = needs(self.app, self.db, criticality='low')
        self.to_hidden = needs(self.app, self.secret, criticality='low')
        self.not_shown = needs(self.db, self.secret, criticality='critical')
        self.user = User.objects.create_user('limited', password='x')
        self.client.force_login(self.user)

    def allow(self, model, *actions, **constraints):
        permission = ObjectPermission.objects.create(
            name=f'{model._meta.label} {actions}', actions=list(actions), constraints=constraints or None)
        permission.object_types.add(ObjectType.objects.get_for_model(model))
        permission.users.add(self.user)

    def key(self, obj):
        return f'{ContentType.objects.get_for_model(obj).pk}:{obj.pk}'

    def test_pages_need_their_permission(self):
        self.allow(Device, 'view')
        for name in ('impact', 'servicemap', 'gaps', 'link_list'):
            self.assertEqual(self.client.get(url(name)).status_code, 403, name)
        tab = reverse('dcim:device_relationships', args=[self.app.pk])
        self.assertEqual(self.client.get(tab).status_code, 403)

    def test_only_visible_relationships_and_names_are_shown(self):
        self.allow(Device, 'view', name__startswith='open-')
        self.allow(Relationship, 'view', criticality='low')
        graph = self.client.get(
            reverse('plugins-api:netbox_relationships-api:graph'), {'object': self.key(self.app)}).json()
        self.assertEqual({edge['relationship'] for edge in graph['edges']}, {self.shown.pk, self.to_hidden.pk})

        pages = [
            url('link_list'), url('relationship_list'), url('relationship', self.to_hidden.pk),
            reverse('dcim:device_relationships', args=[self.app.pk]), f"{url('impact')}?object={self.key(self.secret)}",
            f"{url('relationship_list')}?export=table",
            reverse('plugins-api:netbox_relationships-api:relationship-list'),
        ]
        for page in pages:
            with self.subTest(page):
                response = self.client.get(page)
                self.assertContains(response, 'Hidden object')
                self.assertNotContains(response, 'secret-db')

        impact = self.client.get(url('impact'), {'object': self.key(self.db)})
        self.assertTrue(impact.context['result']['hidden_links'])

    def test_adding_several_follows_the_limits_of_the_permission(self):
        self.allow(Device, 'view')
        self.allow(RelationshipType, 'view')
        self.allow(Relationship, 'add', criticality='low')
        data = {
            'object': self.key(self.db), 'direction': 'needs', 'targets': [self.app.pk], 'status': 'active',
            'target_type': ContentType.objects.get_for_model(Device).pk,
            'type': RelationshipType.objects.get(slug='related-to').pk,
        }
        before = Relationship.objects.count()
        self.client.post(url('relationship_add_many'), {**data, 'criticality': 'high'})
        self.assertEqual(Relationship.objects.count(), before)
        self.client.post(url('relationship_add_many'), {**data, 'criticality': 'low'})
        self.assertEqual(Relationship.objects.count(), before + 1)

    def test_malformed_addresses_are_not_server_errors(self):
        self.allow(Relationship, 'view', 'add')
        self.allow(LogicalService, 'view')
        for page, status in (
            (f"{url('impact')}?object=999999:1", 200), (f"{url('servicemap')}?failed=999999:1", 200),
            (f"{url('servicemap')}?service=abc", 404), (f"{url('relationship_add_many')}?object=999999:1", 302),
            (reverse('plugins-api:netbox_relationships-api:graph') + '?object=999999:1', 400),
        ):
            with self.subTest(page):
                self.assertEqual(self.client.get(page).status_code, status)
