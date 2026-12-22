"""The object types that forms offer."""
from django.contrib.contenttypes.models import ContentType

from core.models import ObjectType


def linkable_types():
    """
    Object types a relationship can join: NetBox objects with their own
    pages (those that can be bookmarked), this plugin's own left out except
    logical services.
    """
    linkable = ObjectType.objects.with_feature('bookmarks').values('pk')
    return ContentType.objects.filter(pk__in=linkable).exclude(
        app_label='netbox_relationships', model__in=('relationship', 'relationshiptype'),
    ).order_by('app_label', 'model')


def linkable_type(value):
    """The linkable content type with this pk (from a form or an address), or None."""
    return linkable_types().filter(pk=value).first() if str(value).isdecimal() else None


def type_label(ct):
    return str(ct.model_class()._meta.verbose_name).capitalize() if ct.model_class() else ct.model
