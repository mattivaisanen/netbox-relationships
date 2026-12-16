"""
What the plugin adds to other NetBox pages:

- a "Relationships" card in the right column of any object's page: how many
  objects it needs and how many need it, the most critical of those, and
  buttons to add a relationship or open the graph;
- an "Impact" button in the page's button bar.
"""
import functools
import logging

from django.contrib.contenttypes.models import ContentType
from django.urls import NoReverseMatch, reverse

from netbox.plugins import PluginTemplateExtension
from utilities.views import get_viewname

from .choices import CriticalityChoices
from .tabs import rows_for, tab_models

logger = logging.getLogger('netbox_relationships.template_content')

PERMISSION = 'netbox_relationships.view_relationship'
_SKIP = {'relationship', 'relationshiptype', 'edgeindex'}
_CRITICALITY_RANK = {value: rank for rank, (value, *_rest) in enumerate(reversed(CriticalityChoices.CHOICES))}


def _never_breaks_the_page(method):
    """
    The card and button sit on every object page, other plugins' too: an
    error in them is logged and the page renders without them.
    """
    @functools.wraps(method)
    def wrapper(self):
        try:
            return method(self)
        except Exception:
            logger.exception('netbox_relationships: could not render %s', method.__name__)
            return ''
    return wrapper


def _applies(context):
    obj = context.get('object')
    request = context.get('request')
    if obj is None or request is None or not hasattr(obj, '_meta'):
        return None
    # Index rows hold integer ids: objects keyed otherwise (UUIDs, names) can't have links.
    if not isinstance(getattr(obj, 'pk', None), int) or isinstance(obj.pk, bool):
        return None
    meta = obj._meta
    if meta.app_label == 'netbox_relationships' and meta.model_name in _SKIP:
        return None
    if not request.user.has_perm(PERMISSION):
        return None
    return obj


def _memo(request, key, compute):
    """compute() once per request (the card and the button share it)."""
    store = request.__dict__.setdefault('_netbox_relationships', {})
    if key not in store:
        store[key] = compute()
    return store[key]


class ObjectRelationships(PluginTemplateExtension):
    models = None

    @_never_breaks_the_page
    def right_page(self):
        obj = _applies(self.context)
        if obj is None:
            return ''
        request = self.context['request']
        rows = _memo(request, ('rows', obj._meta.label_lower, obj.pk), lambda: rows_for(request.user, obj))
        ct = ContentType.objects.get_for_model(obj)
        has_tabs = type(obj) in tab_models()
        object_key = f'{ct.pk}:{obj.pk}'
        add_many = reverse('plugins:netbox_relationships:relationship_add_many')
        all_rows = rows['needs'] + rows['needed_by'] + rows['other']
        return self.render('netbox_relationships/inc/card.html', extra_context={
            'needs_count': len(rows['needs']),
            'needed_by_count': len(rows['needed_by']),
            'other_count': len(rows['other']),
            'through_count': len(rows['through']),
            'derived_count': sum(1 for row in all_rows if not row['manual']),
            'add_needs_url': f'{add_many}?object={object_key}&direction=needs&return_url={request.path}',
            'add_needed_by_url': f'{add_many}?object={object_key}&direction=needed_by&return_url={request.path}',
            'tab_url': _tab_url(obj, 'relationships') if has_tabs else None,
            'graph_url': _tab_url(obj, 'dependency_graph') if has_tabs else None,
            'impact_url': f"{reverse('plugins:netbox_relationships:impact')}?object={object_key}",
            'can_add': request.user.has_perm('netbox_relationships.add_relationship'),
        })

    @_never_breaks_the_page
    def buttons(self):
        obj = _applies(self.context)
        if obj is None:
            return ''
        ct = ContentType.objects.get_for_model(obj)
        return self.render('netbox_relationships/inc/impact_button.html', extra_context={
            'impact_url': f"{reverse('plugins:netbox_relationships:impact')}?object={ct.pk}:{obj.pk}",
        })


def _tab_url(obj, name):
    """The URL of one of our tabs on `obj`'s page (core or any plugin's model), or None."""
    try:
        return reverse(get_viewname(obj, name), args=[obj.pk])
    except NoReverseMatch:
        return None


class RelationshipTypeButtons(PluginTemplateExtension):
    """"Add common types" on the relationship types list."""
    models = ['netbox_relationships.relationshiptype']

    def list_buttons(self):
        request = self.context['request']
        if not request.user.has_perm('netbox_relationships.add_relationshiptype'):
            return ''
        return self.render('netbox_relationships/inc/add_common_types.html')


template_extensions = [ObjectRelationships, RelationshipTypeButtons]
