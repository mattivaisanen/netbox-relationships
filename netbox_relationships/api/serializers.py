from django.contrib.contenttypes.models import ContentType
from rest_framework import serializers

from dcim.api.serializers import DeviceRoleSerializer
from dcim.models import DeviceRole
from netbox.api.fields import ChoiceField, ContentTypeField, SerializedPKRelatedField
from netbox.api.gfk_fields import GFKSerializerField
from netbox.api.serializers import NetBoxModelSerializer
from tenancy.api.serializers import TenantSerializer

from .. import access
from ..choices import (
    CardinalityChoices,
    CategoryChoices,
    CriticalityChoices,
    ImpactChoices,
    RuleDirectionChoices,
    ServiceKindChoices,
    StatusChoices,
)
from ..forms import linkable_types
from ..models import (
    LogicalService,
    NetworkTier,
    Relationship,
    RelationshipRule,
    RelationshipType,
    RuleScope,
    RuleTarget,
)
from ..rules import log_new_rule
from ..scope import kinds_for
from ..validation import roles_in_other_tiers


class RelationshipTypeSerializer(NetBoxModelSerializer):
    category = ChoiceField(choices=CategoryChoices, required=False)
    impact = ChoiceField(choices=ImpactChoices, required=False)
    cardinality = ChoiceField(choices=CardinalityChoices, required=False)
    source_types = ContentTypeField(queryset=ContentType.objects.all(), many=True, required=False)
    target_types = ContentTypeField(queryset=ContentType.objects.all(), many=True, required=False)

    class Meta:
        model = RelationshipType
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'slug', 'forward_label', 'reverse_label', 'category',
            'impact', 'symmetric', 'allow_cycles', 'cardinality', 'source_types', 'target_types',
            'require_description', 'color', 'description', 'owner', 'comments', 'tags', 'custom_fields',
            'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'slug', 'forward_label', 'reverse_label', 'description')


class RelationshipSerializer(NetBoxModelSerializer):
    type = RelationshipTypeSerializer(nested=True)
    source_type = ContentTypeField(queryset=linkable_types())
    source = GFKSerializerField(read_only=True)
    target_type = ContentTypeField(queryset=linkable_types())
    target = GFKSerializerField(read_only=True)
    status = ChoiceField(choices=StatusChoices, required=False)
    criticality = ChoiceField(choices=CriticalityChoices, required=False)
    impact = ChoiceField(choices=ImpactChoices, required=False, allow_blank=True)

    class Meta:
        model = Relationship
        fields = (
            'id', 'url', 'display_url', 'display', 'type', 'source_type', 'source_id', 'source', 'target_type',
            'target_id', 'target', 'status', 'criticality', 'impact', 'label', 'group', 'group_min',
            'description', 'owner', 'comments', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'type', 'source_type', 'source_id', 'target_type', 'target_id')

    def _viewer(self):
        """The user asking, or None when NetBox itself serializes (webhooks)."""
        return getattr(self.context.get('request'), 'user', None)

    def get_display(self, obj):
        return access.relationship_name(obj, self._viewer())

    def to_representation(self, instance):
        data = super().to_representation(instance)
        visible = access.visible_keys(self._viewer(), access.ends_of([instance]))
        for end in ('source', 'target'):
            node = getattr(instance, f'{end}_type_id'), getattr(instance, f'{end}_id')
            if end in data and node not in visible:
                data[end] = None
        return data


class LogicalServiceSerializer(NetBoxModelSerializer):
    kind = ChoiceField(choices=ServiceKindChoices, required=False)
    parent = serializers.PrimaryKeyRelatedField(queryset=LogicalService.objects.all(), required=False,
                                                allow_null=True)
    status = ChoiceField(choices=StatusChoices, required=False)
    criticality = ChoiceField(choices=CriticalityChoices, required=False)
    tenant = TenantSerializer(nested=True, required=False, allow_null=True)

    class Meta:
        model = LogicalService
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'kind', 'parent', 'status', 'criticality', 'tenant',
            'link', 'description', 'owner', 'comments', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'kind', 'description')


class NetworkTierSerializer(NetBoxModelSerializer):
    roles = SerializedPKRelatedField(
        queryset=DeviceRole.objects.all(), serializer=DeviceRoleSerializer, nested=True, required=False, many=True,
    )

    class Meta:
        model = NetworkTier
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'slug', 'level', 'roles', 'description', 'owner',
            'comments', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'slug', 'level', 'description')

    def validate(self, data):
        data = super().validate(data)
        if self.nested:
            return data  # a tier referred to by another object, not one being saved
        taken = roles_in_other_tiers(data.get('roles') or (), getattr(self.instance, 'pk', None))
        if taken:
            raise serializers.ValidationError({'roles': (
                f"These roles already belong to another tier: {', '.join(taken)}"
            )})
        return data


class RuleTargetField(serializers.Field):
    """A rule's targets: [{"object_type": "dcim.device", "object_id": 5}, ...]."""

    def to_representation(self, rule):
        return [
            {'object_type': f'{t.target_type.app_label}.{t.target_type.model}', 'object_id': t.target_id}
            for t in rule.rule_targets.select_related('target_type')
        ]

    def to_internal_value(self, data):
        if not isinstance(data, list):
            raise serializers.ValidationError('A list of {"object_type", "object_id"} objects.')
        found = []
        for item in data:
            try:
                app_label, model = str(item['object_type']).lower().split('.', 1)
                content_type = ContentType.objects.get_by_natural_key(app_label, model)
                object_id = int(item['object_id'])
            except (KeyError, TypeError, ValueError, ContentType.DoesNotExist):
                raise serializers.ValidationError(f'This is not an object: {item!r}')
            model_class = content_type.model_class()
            if model_class is None or not model_class.objects.filter(pk=object_id).exists():
                raise serializers.ValidationError(f'This object does not exist: {item!r}')
            found.append((content_type, object_id))
        # source='*': the value is merged into validated_data under this key.
        return {'targets': found}


class RuleScopeField(serializers.Field):
    """
    A rule's scope rows: [{"object_type": "dcim.site", "object_id": 3, "exclude": false}, ...].
    See scope.py for how they combine.
    """

    def to_representation(self, rule):
        return [
            {'object_type': f'{row.object_type.app_label}.{row.object_type.model}', 'object_id': row.object_id,
             'exclude': row.exclude}
            for row in rule.scope_rows.select_related('object_type')
        ]

    def to_internal_value(self, data):
        if not isinstance(data, list):
            raise serializers.ValidationError('A list of {"object_type", "object_id", "exclude"} objects.')
        found = []
        for item in data:
            (content_type, object_id), = RuleTargetField().to_internal_value([item])['targets']
            found.append((content_type, object_id, bool(item.get('exclude', False))))
        return {'scope': found}


class RelationshipRuleSerializer(NetBoxModelSerializer):
    source_type = ContentTypeField(queryset=linkable_types())
    direction = ChoiceField(choices=RuleDirectionChoices, required=False)
    type = RelationshipTypeSerializer(nested=True)
    status = ChoiceField(choices=StatusChoices, required=False)
    criticality = ChoiceField(choices=CriticalityChoices, required=False)
    impact = ChoiceField(choices=ImpactChoices, required=False, allow_blank=True)
    targets = RuleTargetField(source='*', required=False)
    scope = RuleScopeField(source='*', required=False)

    class Meta:
        model = RelationshipRule
        fields = (
            'id', 'url', 'display_url', 'display', 'name', 'enabled', 'source_type', 'scope', 'source_filter',
            'direction', 'type', 'targets', 'status', 'criticality', 'impact', 'label', 'group', 'group_min',
            'description', 'owner', 'comments', 'tags', 'custom_fields', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'enabled', 'description')

    def validate(self, data):
        if self.nested:
            return super().validate(data)  # a rule referred to by another object
        # NetBox's validate() builds a model instance from the data to run
        # full_clean(); targets and scope are not model fields, so they wait.
        extra = {name: data.pop(name) for name in ('targets', 'scope') if name in data}
        data = super().validate(data)
        data.update(extra)
        # Scope rows must be of a kind the rule's object type offers (scope.py).
        source_type = data.get('source_type') or getattr(self.instance, 'source_type', None)
        model = source_type.model_class() if source_type is not None else None
        kinds = kinds_for(model)
        for content_type, object_id, _exclude in data.get('scope') or ():
            label = f'{content_type.app_label}.{content_type.model}'
            if label not in kinds:
                raise serializers.ValidationError({'scope': f'{label} cannot be used to select objects of this type.'})
        return data

    def _save_targets(self, rule, targets):
        if targets is None:
            return
        rule.rule_targets.all().delete()
        for content_type, object_id in targets:
            RuleTarget.objects.get_or_create(rule=rule, target_type=content_type, target_id=object_id)

    def _save_scope(self, rule, scope):
        if scope is None:
            return
        rule.scope_rows.all().delete()
        for content_type, object_id, exclude in scope:
            RuleScope.objects.update_or_create(
                rule=rule, object_type=content_type, object_id=object_id, defaults={'exclude': exclude},
            )

    def create(self, validated_data):
        targets = validated_data.pop('targets', None)
        scope = validated_data.pop('scope', None)
        rule = super().create(validated_data)
        self._save_targets(rule, targets)
        self._save_scope(rule, scope)
        log_new_rule(rule)
        return rule

    def update(self, instance, validated_data):
        targets = validated_data.pop('targets', None)
        scope = validated_data.pop('scope', None)
        # Before the rule itself: saving that writes the change log.
        self._save_targets(instance, targets)
        self._save_scope(instance, scope)
        return super().update(instance, validated_data)
