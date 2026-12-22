import django_tables2 as tables
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _

from netbox.tables import OrganizationalModelTable, PrimaryModelTable, columns
from tenancy.tables import TenancyColumnsMixin

from . import access
from .models import LogicalService, NetworkTier, Relationship, RelationshipRule, RelationshipType


def _link(obj, visible):
    """A link to an object, or "Hidden object" when the user may not view it."""
    if not visible:
        return access.HIDDEN
    url = obj.get_absolute_url() if hasattr(obj, 'get_absolute_url') else None
    return format_html('<a href="{}">{}</a>', url, obj) if url else str(obj)


def _visible(table, keys_of):
    """
    The (content type id, pk) pairs on this page of the table that the user
    may view, looked up once for all rows. `keys_of(record)` gives a row's pairs.
    """
    if not hasattr(table, '_visible_keys'):
        keys = set().union(*(keys_of(row.record) for row in table.paginated_rows))
        table._visible_keys = access.visible_keys(access.current_user(), keys)
    return table._visible_keys


class EndColumn(tables.Column):
    """The object at one end of a relationship."""

    def __init__(self, end, **kwargs):
        self.end = end
        super().__init__(accessor=end, orderable=False, **kwargs)

    def _shown(self, record, table):
        node = getattr(record, f'{self.end}_type_id'), getattr(record, f'{self.end}_id')
        return node in _visible(table, lambda relationship: access.ends_of([relationship]))

    def render(self, value, record, table):
        return _link(value, self._shown(record, table))

    def value(self, value, record, table):
        """For exports: the name without a link."""
        return str(value if self._shown(record, table) else access.HIDDEN)


class RuleTargetsColumn(tables.Column):
    """The target objects of a rule."""

    def _targets(self, record, table):
        visible = _visible(table, lambda rule: {(t.target_type_id, t.target_id) for t in rule.rule_targets.all()})
        return [(row.target, (row.target_type_id, row.target_id) in visible)
                for row in record.rule_targets.all() if row.target is not None]

    def render(self, record, table):
        return format_html_join(', ', '{}', ((_link(*target),) for target in self._targets(record, table)))

    def value(self, record, table):
        return ', '.join(str(obj if visible else access.HIDDEN) for obj, visible in self._targets(record, table))


class RelationshipTypeTable(OrganizationalModelTable):
    name = tables.Column(linkify=True)
    color = columns.ColorColumn()
    category = columns.ChoiceFieldColumn()
    impact = columns.ChoiceFieldColumn()
    symmetric = columns.BooleanColumn()
    allow_cycles = columns.BooleanColumn(verbose_name=_('Loops'))
    require_description = columns.BooleanColumn(verbose_name=_('Reason required'))
    source_types = columns.ContentTypesColumn()
    target_types = columns.ContentTypesColumn()
    # The views count these as `relationship_count`; the column keeps its name for saved table settings.
    relationships = columns.LinkedCountColumn(
        accessor='relationship_count',
        viewname='plugins:netbox_relationships:relationship_list', url_params={'type_id': 'pk'},
        verbose_name=_('Relationships'),
    )
    tags = columns.TagColumn(url_name='plugins:netbox_relationships:relationshiptype_list')

    class Meta(OrganizationalModelTable.Meta):
        model = RelationshipType
        fields = (
            'pk', 'id', 'name', 'slug', 'forward_label', 'reverse_label', 'color', 'category', 'impact',
            'symmetric', 'allow_cycles', 'cardinality', 'require_description', 'source_types', 'target_types',
            'relationships', 'description', 'tags', 'created', 'last_updated',
        )
        default_columns = ('pk', 'name', 'forward_label', 'reverse_label', 'category', 'impact', 'relationships')


class RelationshipTable(PrimaryModelTable):
    id = tables.Column(linkify=True, verbose_name=_('ID'))
    source_type = columns.ContentTypeColumn(verbose_name=_('Source type'))
    source = EndColumn('source', verbose_name=_('Source'))
    type = tables.Column(linkify=True, verbose_name=_('Type'))
    label = tables.Column(
        accessor='type__forward_label', verbose_name=_('Relationship'),
        linkify=lambda record: record.get_absolute_url(),
    )
    target_type = columns.ContentTypeColumn(verbose_name=_('Target type'))
    target = EndColumn('target', verbose_name=_('Target'))
    status = columns.ChoiceFieldColumn()
    criticality = columns.ChoiceFieldColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_relationships:relationship_list')

    class Meta(PrimaryModelTable.Meta):
        model = Relationship
        empty_text = _(
            'No relationships found. A relationship shows that one object depends on another object or '
            'belongs to it.'
        )
        fields = (
            'pk', 'id', 'source_type', 'source', 'label', 'type', 'target_type', 'target', 'status',
            'criticality', 'description', 'tags', 'created', 'last_updated',
        )
        default_columns = ('pk', 'source', 'label', 'target', 'target_type', 'status', 'criticality', 'description')


class LogicalServiceTable(TenancyColumnsMixin, PrimaryModelTable):
    name = tables.Column(linkify=True)
    kind = columns.ChoiceFieldColumn()
    parent = tables.Column(linkify=True, verbose_name=_('Part of'))
    status = columns.ChoiceFieldColumn()
    criticality = columns.ChoiceFieldColumn()
    link = tables.TemplateColumn(
        template_code='{% if value %}<a href="{{ value }}">{{ value }}</a>{% endif %}', verbose_name=_('Link'),
    )
    tags = columns.TagColumn(url_name='plugins:netbox_relationships:logicalservice_list')

    class Meta(PrimaryModelTable.Meta):
        model = LogicalService
        fields = (
            'pk', 'id', 'name', 'kind', 'parent', 'status', 'criticality', 'tenant', 'tenant_group', 'link',
            'description', 'tags', 'created', 'last_updated',
        )
        default_columns = ('pk', 'name', 'kind', 'parent', 'status', 'criticality', 'tenant')


class NetworkTierTable(OrganizationalModelTable):
    level = tables.Column(verbose_name=_('Level'))
    name = tables.Column(linkify=True)
    roles = columns.ManyToManyColumn(linkify_item=True, verbose_name=_('Device roles'))
    tags = columns.TagColumn(url_name='plugins:netbox_relationships:networktier_list')

    class Meta(OrganizationalModelTable.Meta):
        model = NetworkTier
        fields = ('pk', 'id', 'level', 'name', 'slug', 'roles', 'description', 'tags', 'created', 'last_updated')
        default_columns = ('pk', 'level', 'name', 'roles', 'description')


class RelationshipRuleTable(PrimaryModelTable):
    name = tables.Column(linkify=True)
    enabled = columns.BooleanColumn()
    source_type = columns.ContentTypeColumn(verbose_name=_('Object type'))
    source_filter = tables.Column(verbose_name=_('Filter'))
    direction = columns.ChoiceFieldColumn()
    type = tables.Column(linkify=True, verbose_name=_('Relationship type'))
    targets = RuleTargetsColumn(accessor='pk', orderable=False, verbose_name=_('Targets'))
    status = columns.ChoiceFieldColumn()
    criticality = columns.ChoiceFieldColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_relationships:relationshiprule_list')

    class Meta(PrimaryModelTable.Meta):
        model = RelationshipRule
        fields = (
            'pk', 'id', 'name', 'enabled', 'source_type', 'source_filter', 'direction', 'type', 'targets', 'label',
            'status', 'criticality', 'description', 'tags', 'created', 'last_updated',
        )
        default_columns = ('pk', 'name', 'enabled', 'source_type', 'source_filter', 'type', 'targets', 'status')
