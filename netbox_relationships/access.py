"""
What a user may see. Every page and API answer goes through here, so object
permissions work the same everywhere:

- objects at the ends of a link: `viewable()` and `visible_keys()`;
- relationships entered by hand: `limit_links()`, since the edge index
  holds everyone's links in one table.

A user of None means trusted code (public.py without a user): nothing is
hidden from it.
"""
from collections import defaultdict

from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from netbox.context import current_request

#: Shown in place of an object the user may not view.
HIDDEN = _('Hidden object')


def current_user():
    """The user of the request being handled, or None outside a request."""
    request = current_request.get()
    return getattr(request, 'user', None)


def viewable(model, user):
    """The objects of `model` the user may view. None for a model without object permissions."""
    queryset = model.objects.all()
    if user is None:
        return queryset
    return queryset.restrict(user, 'view') if hasattr(queryset, 'restrict') else queryset.none()


def visible_keys(user, keys):
    """
    The subset of `keys`, (content type id, object id) pairs, the user may
    view: one query per object type. Answers are remembered for the rest of
    the request, so asking for a whole page first saves a query per row.
    """
    keys = set(keys)
    if user is None:
        return keys
    request = current_request.get()
    known = {} if request is None else request.__dict__.setdefault('_relationships_visible', {})
    missing = defaultdict(set)
    for ct_id, pk in keys:
        if (user.pk, ct_id, pk) not in known:
            missing[ct_id].add(pk)
    for ct_id, pks in missing.items():
        model = ContentType.objects.get_for_id(ct_id).model_class()
        found = set(viewable(model, user).filter(pk__in=pks).values_list('pk', flat=True)) if model else set()
        for pk in pks:
            known[(user.pk, ct_id, pk)] = pk in found
    return {(ct_id, pk) for ct_id, pk in keys if known[(user.pk, ct_id, pk)]}


def hidden_keys(user, keys):
    """The subset of `keys` that exists but that the user may not view."""
    keys = set(keys)
    unseen = keys - visible_keys(user, keys)
    return existing_keys(unseen)


def existing_keys(keys):
    """The subset of `keys` whose objects exist."""
    by_type = defaultdict(set)
    for ct_id, pk in keys:
        by_type[ct_id].add(pk)
    found = set()
    for ct_id, pks in by_type.items():
        model = ContentType.objects.get_for_id(ct_id).model_class()
        if model is not None:
            found |= {(ct_id, pk) for pk in model.objects.filter(pk__in=pks).values_list('pk', flat=True)}
    return found


def ends_of(relationships):
    """The (content type id, object id) pairs at both ends of these relationships."""
    ends = set()
    for rel in relationships:
        ends |= {(rel.source_type_id, rel.source_id), (rel.target_type_id, rel.target_id)}
    return ends


def end_name(relationship, end, user):
    """The name of the object at one end ('source' or 'target'), as this user may see it."""
    node = getattr(relationship, f'{end}_type_id'), getattr(relationship, f'{end}_id')
    obj = getattr(relationship, end)
    return str(obj) if obj is None or node in visible_keys(user, ends_of([relationship])) else str(HIDDEN)


def relationship_name(relationship, user):
    """str(relationship), with the names of objects the user may not view left out."""
    source, target = (end_name(relationship, end, user) for end in ('source', 'target'))
    return f'{source} {relationship.type.forward_label} {target}'


def limit_links(queryset, user):
    """Index rows without the hand-made relationships the user may not view."""
    if user is None or user.is_superuser:
        return queryset
    from .models import Relationship

    visible = Relationship.objects.restrict(user, 'view').values('pk')
    return queryset.filter(Q(relationship__isnull=True) | Q(relationship_id__in=visible))


def has_hidden_links(user):
    """True when some relationships are kept from this user, so an analysis may be incomplete."""
    if user is None or user.is_superuser:
        return False
    from .models import Relationship

    visible = Relationship.objects.restrict(user, 'view').values('pk')
    return Relationship.objects.exclude(pk__in=visible).exists()
