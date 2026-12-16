"""
A rule's scope: which objects it picks, as rows of "include or exclude,
a kind, the objects" (RuleScope), like the calendar plugin's event scope.

- Rows of a *criterion* kind (site, region, cluster, role, tag, ...) pick
  devices or VMs by where or what they are. Several objects in one kind
  match any of them; different kinds must all match: role "access" or
  "core", and site "HQ".
- Rows of the rule's own object type pick those objects one by one. They
  are always in, whatever the criteria say.
- The rule's filter (a list view's query string) is one more criterion.
- Exclude rows always win: an excluded site leaves out every object there,
  also one picked by hand.
- No criteria, no filter and no picked objects: every object of the type.

Criteria only exist for devices and VMs. For other object types a rule
picks objects one by one, by filter, or both.
"""
from collections import OrderedDict

from django.db.models import Q


def _tree(obj):
    """`obj` and everything below it, for nested kinds (regions, locations, roles...)."""
    try:
        return obj.get_descendants(include_self=True)
    except AttributeError:
        return [obj]


#: How a criterion picks devices, by kind ("app.model" of the scope object).
DEVICE_CRITERIA = OrderedDict((
    ('dcim.site', lambda obj: Q(site=obj)),
    ('dcim.region', lambda obj: Q(site__region__in=_tree(obj))),
    ('dcim.sitegroup', lambda obj: Q(site__group__in=_tree(obj))),
    ('dcim.location', lambda obj: Q(location__in=_tree(obj))),
    ('dcim.rack', lambda obj: Q(rack=obj)),
    ('dcim.devicerole', lambda obj: Q(role__in=_tree(obj))),
    ('dcim.devicetype', lambda obj: Q(device_type=obj)),
    ('dcim.manufacturer', lambda obj: Q(device_type__manufacturer=obj)),
    ('dcim.platform', lambda obj: Q(platform__in=_tree(obj))),
    ('virtualization.cluster', lambda obj: Q(cluster=obj)),
    ('tenancy.tenant', lambda obj: Q(tenant=obj)),
    ('tenancy.tenantgroup', lambda obj: Q(tenant__group__in=_tree(obj))),
    ('extras.tag', lambda obj: Q(tags=obj)),
    # A device is in a VLAN when one of its interfaces carries it, untagged or tagged.
    ('ipam.vlan', lambda obj: Q(interfaces__untagged_vlan=obj) | Q(interfaces__tagged_vlans=obj)),
))

#: How a criterion picks VMs. A VM is at a site, region or location when it
#: says so itself or when its cluster is scoped there.
VM_CRITERIA = OrderedDict((
    ('dcim.site', lambda obj: Q(site=obj) | Q(cluster___site=obj)),
    ('dcim.region', lambda obj: Q(site__region__in=_tree(obj)) | Q(cluster___region__in=_tree(obj))),
    ('dcim.sitegroup', lambda obj: Q(site__group__in=_tree(obj)) | Q(cluster___site_group__in=_tree(obj))),
    ('dcim.location', lambda obj: Q(cluster___location__in=_tree(obj))),
    ('dcim.device', lambda obj: Q(device=obj)),
    ('dcim.devicerole', lambda obj: Q(role__in=_tree(obj))),
    ('dcim.platform', lambda obj: Q(platform__in=_tree(obj))),
    ('virtualization.cluster', lambda obj: Q(cluster=obj)),
    ('virtualization.clustergroup', lambda obj: Q(cluster__group=obj)),
    ('virtualization.clustertype', lambda obj: Q(cluster__type=obj)),
    ('tenancy.tenant', lambda obj: Q(tenant=obj)),
    ('tenancy.tenantgroup', lambda obj: Q(tenant__group__in=_tree(obj))),
    ('extras.tag', lambda obj: Q(tags=obj)),
    ('ipam.vlan', lambda obj: Q(interfaces__untagged_vlan=obj) | Q(interfaces__tagged_vlans=obj)),
))

CRITERIA = {
    'dcim.device': DEVICE_CRITERIA,
    'virtualization.virtualmachine': VM_CRITERIA,
}


def criteria_for(model):
    """{kind: Q maker} for objects of `model`; empty for types without criteria."""
    if model is None:
        return {}
    return CRITERIA.get(model._meta.label_lower, {})


def kinds_for(model):
    """Kinds a scope row may have for a rule on `model`: its criteria, then the type itself."""
    if model is None:
        return []
    return list(criteria_for(model)) + [model._meta.label_lower]


class Scope:
    """
    The scope rows of one rule, read once: `rows` is a list of
    (kind, object, exclude), kind as "app.model", object None when it was
    deleted since.
    """

    def __init__(self, model, rows, filtered=None):
        self.model = model
        self.criteria = OrderedDict()   # kind -> [objects], included
        self.excluded = OrderedDict()   # kind -> [objects]
        self.picked = []                # objects of the rule's own type, included
        self.picked_out = []            # objects of the rule's own type, excluded
        # Whether any object was picked by hand, also one deleted since: a
        # rule whose picked objects are all gone picks nothing, never everything.
        self.had_picks = False
        # A queryset of objects matching the rule's filter, or None without one.
        self.filtered = filtered
        makers = criteria_for(model)
        own = model._meta.label_lower if model is not None else None
        for kind, obj, exclude in rows:
            # `obj` is None for an object deleted since. An included criterion
            # whose objects are all gone matches nothing, so the rule shrinks
            # instead of widening; a gone excluded object leaves nothing out.
            if kind == own:
                self.had_picks = self.had_picks or not exclude
                if obj is not None:
                    (self.picked_out if exclude else self.picked).append(obj)
            elif kind in makers:
                found = (self.excluded if exclude else self.criteria).setdefault(kind, [])
                if obj is not None:
                    found.append(obj)
            elif not exclude:
                # A kind this object type has no criterion for (a row left from
                # another type, or sent through the API): it matches nothing,
                # so the rule shrinks instead of picking every object.
                self.criteria.setdefault(kind, [])

    @property
    def has_conditions(self):
        return bool(self.criteria) or self.filtered is not None

    def _kind_q(self, kind, objects):
        """Objects of one kind: any of them."""
        maker = criteria_for(self.model)[kind]
        q = Q(pk__in=[])  # no objects left: nothing
        for obj in objects:
            q |= maker(obj)
        return q

    def queryset(self, base):
        """The objects in `base` the scope picks."""
        if self.has_conditions:
            picked = base
            for kind, objects in self.criteria.items():
                # Filtered by pk: several kinds over the same many-to-many
                # (tags and VLANs) must not have to match one joined row.
                picked = picked.filter(pk__in=base.filter(self._kind_q(kind, objects)).values('pk'))
            if self.filtered is not None:
                picked = picked.filter(pk__in=self.filtered.values('pk'))
            chosen = Q(pk__in=picked.values('pk'))
        elif self.had_picks:
            chosen = Q(pk__in=[])
        else:
            chosen = Q(pk__in=base.values('pk'))
        if self.picked:
            chosen |= Q(pk__in=[obj.pk for obj in self.picked])
        found = base.filter(chosen)
        for kind, objects in self.excluded.items():
            found = found.exclude(pk__in=base.filter(self._kind_q(kind, objects)).values('pk'))
        if self.picked_out:
            found = found.exclude(pk__in=[obj.pk for obj in self.picked_out])
        return found
