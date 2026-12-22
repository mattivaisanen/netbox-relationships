"""
Relationship rules: "every object matching a filter needs these objects".

A rule picks objects with scope rows (scope.py: devices and VMs by site,
cluster, role, tag..., any object one by one) and, optionally, the same
filters as NetBox's list views (the part of a list view's address after
"?"), so anything that can be filtered there can be picked: IP addresses by
prefix, objects of other plugins. Its links are live index
rows with origin "rule", owned by the rule:

- saving a rule (or changing its targets) works its links out again;
- saving an object of a rule's type re-checks that one object, so a new
  device that matches gets the links at once, and one that stops matching
  loses them;
- deleting an object drops its links (signals.py), and the nightly rebuild
  catches anything a signal missed (bulk SQL, restores).
"""
import logging

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.http import QueryDict
from django.utils.translation import gettext as _

from netbox.context import current_request
from netbox.registry import registry

from .choices import RuleDirectionChoices

logger = logging.getLogger('netbox_relationships.rules')

#: Origin of index rows made by rules.
RULE = 'rule'

#: Query parameters of list views that are not filters.
NOT_FILTERS = {'page', 'per_page', 'sort', 'export', 'embedded', 'ordering', 'brief', 'fields', 'omit'}


def filterset_for(model):
    """NetBox's filter set of `model` (core or plugin), or None."""
    if model is None:
        return None
    return registry['filtersets'].get(model._meta.label_lower)


def _query(text):
    """A QueryDict from a filter, also when a whole list view address was pasted."""
    text = (text or '').strip()
    if '?' in text:
        text = text.split('?', 1)[1]
    query = QueryDict(text, mutable=True)
    for name in NOT_FILTERS:
        query.pop(name, None)
    return query


def filter_error(model, text):
    """Why `text` is not a usable filter of `model`, or None. An empty filter picks every object."""
    if model is None:
        return _('This object type no longer exists.')
    query = _query(text)
    if not query:
        return None
    filterset_class = filterset_for(model)
    if filterset_class is None:
        return _('Objects of this type cannot be filtered.')
    # A misspelled name would be ignored and match every object.
    unknown = [name for name in query if name not in filterset_class.base_filters]
    if unknown:
        return _('Unknown filter: {names}.').format(names=', '.join(unknown))
    filterset = filterset_class(query, model.objects.all())
    if not filterset.is_valid():
        return '; '.join(f'{name}: {" ".join(errors)}' for name, errors in filterset.errors.items())
    return None


def filtered(model, text, base=None):
    """Objects of `model` matching the filter `text` (a queryset), or None for an empty filter."""
    query = _query(text)
    if not query:
        return None
    base = base if base is not None else model.objects.all()
    filterset_class = filterset_for(model)
    if filterset_class is None:
        return base.none()
    filterset = filterset_class(query, base)
    return filterset.qs if filterset.is_valid() else base.none()


def scope_of(rule):
    """The rule's Scope (scope.py): its rows and its filter."""
    from .scope import Scope

    model = rule.source_type.model_class()
    rows = []
    for row in rule.scope_rows.select_related('object_type'):
        rows.append((f'{row.object_type.app_label}.{row.object_type.model}', row.object, row.exclude))
    return Scope(model, rows, filtered(model, rule.source_filter) if model is not None else None)


def matches(rule, queryset=None, scope=None):
    """The objects the rule picks (a queryset), restricted to `queryset` when given."""
    model = rule.source_type.model_class()
    if model is None:
        return []
    base = queryset if queryset is not None else model.objects.all()
    return (scope or scope_of(rule)).queryset(base)


def _rows(rule, objects):
    """Index rows of `rule` for these matching objects (model instances or pks)."""
    from .models import EdgeIndex

    rtype = rule.type
    rule_ct = ContentType.objects.get_for_model(rule)
    source_ct = rule.source_type
    targets = list(rule.rule_targets.values_list('target_type_id', 'target_id'))
    rows = []
    for obj in objects:
        pk = getattr(obj, 'pk', obj)
        for target_type_id, target_id in targets:
            if (target_type_id, target_id) == (source_ct.pk, pk):
                continue  # an object never needs itself
            ends = ((source_ct.pk, pk), (target_type_id, target_id))
            if rule.direction == RuleDirectionChoices.NEEDED_BY:
                ends = ends[::-1]
            rows.append(EdgeIndex(
                source_type_id=ends[0][0], source_id=ends[0][1], target_type_id=ends[1][0], target_id=ends[1][1],
                origin=RULE, rtype=rtype, owner_type=rule_ct, owner_id=rule.pk,
                label=rtype.forward_label, reverse_label=rtype.reverse_label,
                impact=rule.impact or rtype.impact, symmetric=rtype.symmetric,
                status=rule.status, criticality=rule.criticality, color=rtype.color,
                group=rule.group, group_min=rule.group_min or 1, note=(rule.label or rule.name)[:200],
            ))
    return rows


def _owned(rule):
    from .models import EdgeIndex
    return EdgeIndex.objects.filter(origin=RULE, owner_type=ContentType.objects.get_for_model(rule), owner_id=rule.pk)


def refresh_rule(rule):
    """Work out every link of one rule again."""
    from .edges import BATCH
    from .models import EdgeIndex

    with transaction.atomic():
        _owned(rule).delete()
        if rule.enabled:
            EdgeIndex.objects.bulk_create(_rows(rule, matches(rule).values_list('pk', flat=True)), batch_size=BATCH)


def drop_rule(rule):
    _owned(rule).delete()


def refresh_object(obj):
    """Re-check one saved object against every enabled rule for its type."""
    from .edges import BATCH
    from .models import EdgeIndex, RelationshipRule

    ct = ContentType.objects.get_for_model(obj)
    rules = list(RelationshipRule.objects.filter(source_type=ct, enabled=True).select_related('type', 'source_type'))
    if not rules:
        return
    with transaction.atomic():
        for rule in rules:
            side = 'source' if rule.direction == RuleDirectionChoices.NEEDS else 'target'
            _owned(rule).filter(**{f'{side}_type': ct, f'{side}_id': obj.pk}).delete()
            if matches(rule, type(obj).objects.filter(pk=obj.pk)).exists():
                EdgeIndex.objects.bulk_create(_rows(rule, [obj.pk]), batch_size=BATCH)


def rebuild_rows():
    """Index rows of every enabled rule (for edges.rebuild())."""
    from .models import RelationshipRule

    rows = []
    for rule in RelationshipRule.objects.filter(enabled=True).select_related('type', 'source_type'):
        rows.extend(_rows(rule, matches(rule).values_list('pk', flat=True)))
    return rows


def log_new_rule(rule):
    """
    A new rule is logged before its targets and scope rows can be saved: add
    them to that log entry. (An edit saves them first, so it needs nothing.)
    """
    from core.models import ObjectChange

    request = current_request.get()
    if request is None:
        return
    entry = ObjectChange.objects.filter(
        changed_object_type=ContentType.objects.get_for_model(rule), changed_object_id=rule.pk, request_id=request.id,
    ).first()
    if entry is not None:
        entry.postchange_data = rule.serialize_object()
        entry.save()
