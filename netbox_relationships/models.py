"""
The plugin's models.

- RelationshipType: what a kind of link means (labels, category, impact).
- Relationship: one link, entered by hand, between any two objects.
- LogicalService: a business service, application or external service,
  for things NetBox has no object for.
- NetworkTier: a level of the network (core, edge...) made of device roles;
  optional: an override for which end of a network cable needs the other.
- RelationshipRule: "every object matching a filter needs these objects",
  for groups of objects that share a dependency. Its links are live.
- EdgeIndex: every link in one narrow table, hand-made and derived from
  NetBox's own data. Internal: it is what graphs and impact analysis read.
"""
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from netbox.models import OrganizationalModel, PrimaryModel
from netbox.models.features import ContactsMixin
from utilities.fields import ColorField

from .choices import (
    CardinalityChoices,
    CategoryChoices,
    CriticalityChoices,
    ImpactChoices,
    RuleDirectionChoices,
    ServiceKindChoices,
    StatusChoices,
)
from .constants import MANUAL


class RelationshipType(OrganizationalModel):
    """A kind of link, such as "Depends on" or "Runs on"."""
    forward_label = models.CharField(
        verbose_name=_('forward label'), max_length=100,
        help_text=_('The text from source to target, for example "depends on".'),
    )
    reverse_label = models.CharField(
        verbose_name=_('reverse label'), max_length=100,
        help_text=_('The text from target to source, for example "is required by".'),
    )
    category = models.CharField(
        verbose_name=_('category'), max_length=30, choices=CategoryChoices, default=CategoryChoices.DEPENDENCY,
    )
    impact = models.CharField(
        verbose_name=_('impact'), max_length=10, choices=ImpactChoices, default=ImpactChoices.HARD,
        help_text=_('The effect on the source when the target fails. Hard: the source goes down. Soft: the '
                    'source is degraded. None: no effect.'),
    )
    symmetric = models.BooleanField(
        verbose_name=_('symmetric'), default=False,
        help_text=_('A relationship without a direction. Both objects are treated the same.'),
    )
    allow_cycles = models.BooleanField(
        verbose_name=_('allow loops'), default=False,
        help_text=_('Allow a chain of relationships of this type to return to the object where it started.'),
    )
    cardinality = models.CharField(
        verbose_name=_('cardinality'), max_length=20, choices=CardinalityChoices,
        default=CardinalityChoices.MANY_TO_MANY,
    )
    source_types = models.ManyToManyField(
        to='contenttypes.ContentType', related_name='+', blank=True, verbose_name=_('source types'),
        help_text=_('The object types that can be the source. Leave blank to allow all object types.'),
    )
    target_types = models.ManyToManyField(
        to='contenttypes.ContentType', related_name='+', blank=True, verbose_name=_('target types'),
        help_text=_('The object types that can be the target. Leave blank to allow all object types.'),
    )
    require_description = models.BooleanField(
        verbose_name=_('require a reason'), default=False,
        help_text=_('A description is required for every relationship of this type.'),
    )
    color = ColorField(verbose_name=_('color'), default='9e9e9e')

    class Meta:
        ordering = ('name',)
        verbose_name = _('relationship type')
        verbose_name_plural = _('relationship types')

    def get_category_color(self):
        return CategoryChoices.colors.get(self.category)

    def get_impact_color(self):
        return ImpactChoices.colors.get(self.impact)


class Relationship(PrimaryModel):
    """One link between two objects of any type, entered by hand."""
    type = models.ForeignKey(
        to=RelationshipType, on_delete=models.PROTECT, related_name='relationships', verbose_name=_('type'),
    )
    source_type = models.ForeignKey(to='contenttypes.ContentType', on_delete=models.CASCADE, related_name='+')
    source_id = models.PositiveBigIntegerField()
    source = GenericForeignKey(ct_field='source_type', fk_field='source_id')
    target_type = models.ForeignKey(to='contenttypes.ContentType', on_delete=models.CASCADE, related_name='+')
    target_id = models.PositiveBigIntegerField()
    target = GenericForeignKey(ct_field='target_type', fk_field='target_id')
    status = models.CharField(
        verbose_name=_('status'), max_length=20, choices=StatusChoices, default=StatusChoices.ACTIVE,
    )
    criticality = models.CharField(
        verbose_name=_('criticality'), max_length=10, choices=CriticalityChoices, default=CriticalityChoices.MEDIUM,
    )
    impact = models.CharField(
        verbose_name=_('impact'), max_length=10, choices=ImpactChoices, blank=True,
        help_text=_('The effect on the source when the target fails. Hard: the source goes down. Soft: the '
                    'source is degraded. None: no effect. Leave blank to use the default of the relationship '
                    'type.'),
    )
    label = models.CharField(
        verbose_name=_('label'), max_length=100, blank=True,
        help_text=_('The purpose of the link in a few words, for example "SQL for reporting". It is shown on '
                    'the graph.'),
    )
    group = models.CharField(
        verbose_name=_('redundancy group'), max_length=50, blank=True,
        help_text=_('Links from the same source with the same group name are redundant. If one target fails, '
                    'the others are used.'),
    )
    group_min = models.PositiveSmallIntegerField(
        verbose_name=_('minimum required'), default=1,
        help_text=_('How many targets in the group must work for the source to work.'),
    )

    clone_fields = (
        'type', 'source_type', 'source_id', 'target_type', 'status', 'criticality', 'impact', 'group', 'group_min',
    )

    class Meta:
        ordering = ('type', 'source_type', 'source_id', 'target_type', 'target_id')
        verbose_name = _('relationship')
        verbose_name_plural = _('relationships')
        constraints = (
            models.UniqueConstraint(
                fields=('type', 'source_type', 'source_id', 'target_type', 'target_id'),
                name='netbox_relationships_relationship_unique',
            ),
        )
        indexes = (
            models.Index(fields=('source_type', 'source_id')),
            models.Index(fields=('target_type', 'target_id')),
        )

    def __str__(self):
        if not self.type_id:
            return super().__str__()
        return f'{self.source} {self.type.forward_label} {self.target}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_relationships:relationship', args=[self.pk])

    def get_status_color(self):
        return StatusChoices.colors.get(self.status)

    def get_criticality_color(self):
        return CriticalityChoices.colors.get(self.criticality)

    @property
    def effective_impact(self):
        """The link's own impact, or its type's when it has none."""
        return self.impact or (self.type.impact if self.type_id else ImpactChoices.HARD)

    def get_effective_impact_display(self):
        return dict((value, label) for value, label, *_rest in ImpactChoices.CHOICES).get(self.effective_impact)

    def get_effective_impact_color(self):
        return ImpactChoices.colors.get(self.effective_impact)

    def clean(self):
        super().clean()
        # Imported here: validation reads the edge index, which imports models.
        from .validation import relationship_errors
        errors = relationship_errors(self)
        if errors:
            raise ValidationError(errors)


class LogicalService(ContactsMixin, PrimaryModel):
    """A business service, application, component or external service."""
    name = models.CharField(verbose_name=_('name'), max_length=100, unique=True)
    kind = models.CharField(
        verbose_name=_('type'), max_length=30, choices=ServiceKindChoices, default=ServiceKindChoices.APPLICATION,
    )
    parent = models.ForeignKey(
        to='self', on_delete=models.SET_NULL, related_name='children', blank=True, null=True,
        verbose_name=_('part of'), help_text=_('The business service or application that this service '
                                               'belongs to.'),
    )
    status = models.CharField(
        verbose_name=_('status'), max_length=20, choices=StatusChoices, default=StatusChoices.ACTIVE,
    )
    criticality = models.CharField(
        verbose_name=_('criticality'), max_length=10, choices=CriticalityChoices, default=CriticalityChoices.MEDIUM,
    )
    tenant = models.ForeignKey(
        to='tenancy.Tenant', on_delete=models.PROTECT, related_name='+', blank=True, null=True,
        verbose_name=_('tenant'),
    )
    link = models.URLField(
        verbose_name=_('link'), max_length=300, blank=True, help_text=_('A link to the service or its documentation.'),
    )

    clone_fields = ('kind', 'parent', 'status', 'criticality', 'tenant')

    class Meta:
        ordering = ('name',)
        verbose_name = _('logical service')
        verbose_name_plural = _('logical services')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_relationships:logicalservice', args=[self.pk])

    def get_kind_color(self):
        return ServiceKindChoices.colors.get(self.kind)

    def get_status_color(self):
        return StatusChoices.colors.get(self.status)

    def get_criticality_color(self):
        return CriticalityChoices.colors.get(self.criticality)

    def clean(self):
        super().clean()
        # A service can't be part of itself, directly or further up.
        node, seen = self.parent, set()
        while node is not None and node.pk not in seen:
            if self.pk and node.pk == self.pk:
                raise ValidationError({'parent': _('A service cannot be part of itself.')})
            seen.add(node.pk)
            node = node.parent


class NetworkTier(OrganizationalModel):
    """
    One level of the network, made of device roles. A cable between devices
    in two tiers becomes "uplinks to": the device in the lower tier (higher
    level number) needs the one above. When any tier exists, these replace
    the `network_tiers` setting.
    """
    level = models.PositiveSmallIntegerField(
        verbose_name=_('level'), unique=True,
        help_text=_('The position in the network, starting from the top. Level 1 is the top, and lower tiers '
                    'have higher numbers.'),
    )
    roles = models.ManyToManyField(
        to='dcim.DeviceRole', related_name='+', blank=True, verbose_name=_('device roles'),
        help_text=_('Devices with these roles belong to this tier. A role can belong to only one tier.'),
    )

    class Meta:
        ordering = ('level',)
        verbose_name = _('network tier')
        verbose_name_plural = _('network tiers')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_relationships:networktier', args=[self.pk])


class RelationshipRule(PrimaryModel):
    """
    Links every object that matches a filter to the same target objects,
    such as "every device with role X at site Y needs the DNS servers".
    The links are worked out live (origin "rule"): an object that starts
    matching gets them, one that stops matching loses them.
    """
    name = models.CharField(verbose_name=_('name'), max_length=100, unique=True)
    enabled = models.BooleanField(verbose_name=_('enabled'), default=True)
    source_type = models.ForeignKey(
        to='contenttypes.ContentType', on_delete=models.CASCADE, related_name='+', verbose_name=_('object type'),
        help_text=_('The type of objects that the rule applies to.'),
    )
    source_filter = models.CharField(
        verbose_name=_('filter'), max_length=1000, blank=True,
        help_text=_('The filter of an object list, as shown in its address. For example, '
                    '"role=access-switch&status=active". Objects must match this filter and the scope rows.'),
    )
    direction = models.CharField(
        verbose_name=_('direction'), max_length=10, choices=RuleDirectionChoices,
        default=RuleDirectionChoices.NEEDS,
    )
    type = models.ForeignKey(
        to=RelationshipType, on_delete=models.PROTECT, related_name='rules', verbose_name=_('relationship type'),
    )
    status = models.CharField(
        verbose_name=_('status'), max_length=20, choices=StatusChoices, default=StatusChoices.ACTIVE,
    )
    criticality = models.CharField(
        verbose_name=_('criticality'), max_length=10, choices=CriticalityChoices, default=CriticalityChoices.MEDIUM,
    )
    impact = models.CharField(
        verbose_name=_('impact'), max_length=10, choices=ImpactChoices, blank=True,
        help_text=_('The effect on an object when a required object fails. Hard: the object goes down. Soft: '
                    'the object is degraded. None: no effect. Leave blank to use the default of the '
                    'relationship type.'),
    )
    label = models.CharField(verbose_name=_('label'), max_length=100, blank=True)
    group = models.CharField(
        verbose_name=_('redundancy group'), max_length=50, blank=True,
        help_text=_('If there are several targets, they are redundant. If one target fails, the others are '
                    'used.'),
    )
    group_min = models.PositiveSmallIntegerField(verbose_name=_('minimum required'), default=1)

    clone_fields = ('source_type', 'direction', 'type', 'status', 'criticality', 'impact', 'group', 'group_min')

    class Meta:
        ordering = ('name',)
        verbose_name = _('relationship rule')
        verbose_name_plural = _('relationship rules')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_relationships:relationshiprule', args=[self.pk])

    def get_status_color(self):
        return StatusChoices.colors.get(self.status)

    def get_criticality_color(self):
        return CriticalityChoices.colors.get(self.criticality)

    @property
    def effective_impact(self):
        return self.impact or (self.type.impact if self.type_id else ImpactChoices.HARD)

    @property
    def targets(self):
        """The rule's target objects (those that still exist)."""
        return [t.target for t in self.rule_targets.all() if t.target is not None]

    def serialize_object(self, exclude=None):
        """For the change log: also the targets and scope rows, which have no log of their own."""
        data = super().serialize_object(exclude=exclude)
        if self.pk:
            data['targets'] = [
                {'object_type': f'{row.target_type.app_label}.{row.target_type.model}', 'object_id': row.target_id}
                for row in self.rule_targets.select_related('target_type')
            ]
            data['scope'] = [
                {'object_type': f'{row.object_type.app_label}.{row.object_type.model}', 'object_id': row.object_id,
                 'exclude': row.exclude} for row in self.scope_rows.select_related('object_type')
            ]
        return data

    def clean(self):
        super().clean()
        # Imported here: rules.py reads NetBox's filter sets, which need the app registry.
        from .rules import filter_error
        if self.source_type_id:
            error = filter_error(self.source_type.model_class(), self.source_filter)
            if error:
                raise ValidationError({'source_filter': error})


class RuleTarget(models.Model):
    """One target object of a rule. Edited with the rule, and part of the rule's change log."""
    rule = models.ForeignKey(to=RelationshipRule, on_delete=models.CASCADE, related_name='rule_targets')
    target_type = models.ForeignKey(to='contenttypes.ContentType', on_delete=models.CASCADE, related_name='+')
    target_id = models.PositiveBigIntegerField()
    target = GenericForeignKey(ct_field='target_type', fk_field='target_id')

    class Meta:
        ordering = ('rule', 'target_type', 'target_id')
        verbose_name = _('rule target')
        verbose_name_plural = _('rule targets')
        constraints = (
            models.UniqueConstraint(fields=('rule', 'target_type', 'target_id'),
                                    name='netbox_relationships_ruletarget_unique'),
        )
        indexes = (models.Index(fields=('target_type', 'target_id')),)

    def __str__(self):
        return f'{self.rule}: {self.target}'


class RuleScope(models.Model):
    """
    One row of a rule's scope: an object that picks (or, with `exclude`,
    leaves out) the rule's objects. A site picks the devices at that site,
    a device of the rule's own type picks just that device. See scope.py.
    Edited with the rule, and part of the rule's change log.
    """
    rule = models.ForeignKey(to=RelationshipRule, on_delete=models.CASCADE, related_name='scope_rows')
    object_type = models.ForeignKey(to='contenttypes.ContentType', on_delete=models.CASCADE, related_name='+')
    object_id = models.PositiveBigIntegerField()
    object = GenericForeignKey(ct_field='object_type', fk_field='object_id')
    exclude = models.BooleanField(default=False)

    class Meta:
        ordering = ('rule', 'exclude', 'object_type', 'object_id')
        verbose_name = _('rule scope')
        verbose_name_plural = _('rule scopes')
        constraints = (
            models.UniqueConstraint(fields=('rule', 'object_type', 'object_id'),
                                    name='netbox_relationships_rulescope_unique'),
        )
        indexes = (models.Index(fields=('object_type', 'object_id')),)

    def __str__(self):
        return f'{self.rule}: {"not " if self.exclude else ""}{self.object}'


class EdgeIndex(models.Model):
    """
    One link between two objects, as graphs and impact analysis read it.

    Rows with origin "manual" mirror a Relationship. Every other origin is
    the key of an edge provider in derived.py, and `owner` is the object
    whose data the row was worked out from (a VM for "VM runs on cluster",
    a cable for "connects to"), so a change to that object refreshes only
    its rows. Not shown in the UI.
    """
    source_type = models.ForeignKey(to=ContentType, on_delete=models.CASCADE, related_name='+')
    source_id = models.PositiveBigIntegerField()
    target_type = models.ForeignKey(to=ContentType, on_delete=models.CASCADE, related_name='+')
    target_id = models.PositiveBigIntegerField()
    origin = models.CharField(max_length=30, default=MANUAL)
    relationship = models.OneToOneField(
        to=Relationship, on_delete=models.CASCADE, related_name='edge', blank=True, null=True,
    )
    rtype = models.ForeignKey(
        to=RelationshipType, on_delete=models.CASCADE, related_name='+', blank=True, null=True,
    )
    owner_type = models.ForeignKey(to=ContentType, on_delete=models.CASCADE, related_name='+', blank=True, null=True)
    owner_id = models.PositiveBigIntegerField(blank=True, null=True)
    label = models.CharField(max_length=100)
    reverse_label = models.CharField(max_length=100)
    impact = models.CharField(max_length=10, choices=ImpactChoices)
    symmetric = models.BooleanField(default=False)
    status = models.CharField(max_length=20, default=StatusChoices.ACTIVE)
    criticality = models.CharField(max_length=10, default=CriticalityChoices.MEDIUM)
    color = models.CharField(max_length=6, default='9e9e9e')
    #: Redundancy group of the source: edges from one source with the same
    #: group back each other up; the source needs `group_min` of them.
    group = models.CharField(max_length=50, blank=True)
    group_min = models.PositiveSmallIntegerField(default=1)
    #: How many physical links an edge stands for (parallel cables, LAGs).
    link_count = models.PositiveIntegerField(default=1)
    #: Free text shown with the edge: a relationship's label, or where a
    #: derived edge comes from.
    note = models.CharField(max_length=200, blank=True)
    #: What the link runs through, as "<content type id>:<pk>" strings: for
    #: a network link every cable, front and rear port, patch panel,
    #: circuit and wireless link on its cable path, and the interfaces at
    #: both ends. Failing any of them breaks the link (impact analysis).
    hops = ArrayField(base_field=models.CharField(max_length=40), default=list, blank=True)

    class Meta:
        verbose_name = _('edge')
        verbose_name_plural = _('edges')
        indexes = (
            models.Index(fields=('source_type', 'source_id')),
            models.Index(fields=('target_type', 'target_id')),
            models.Index(fields=('origin', 'owner_type', 'owner_id')),
            GinIndex(fields=('hops',), name='netbox_relationships_hops'),
        )

    def __str__(self):
        return f'{self.source_type_id}:{self.source_id} {self.label} {self.target_type_id}:{self.target_id}'

    @property
    def is_manual(self):
        return self.origin == MANUAL
