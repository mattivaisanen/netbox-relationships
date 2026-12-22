"""What the pages outside NetBox's generic views share."""
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.views.generic import View

from utilities.views import ConditionalLoginRequiredMixin

from .. import access
from ..graph import parse_key


class _PermissionView(View):
    #: The permission every method of the view needs.
    permission = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.has_perm(self.permission):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class PluginView(ConditionalLoginRequiredMixin, _PermissionView):
    """Base of the pages that are not NetBox's generic views: sign in first, then the permission."""


def objects_from(request, param='object'):
    """(ct, pk) pairs from repeated ?object=<ct>:<pk> parameters."""
    found = []
    for value in request.GET.getlist(param):
        parsed = parse_key(value)
        if parsed and parsed not in found:
            found.append(parsed)
    return found


def object_from(request, value):
    """The object behind "<ct>:<pk>" if the user may view it, else None."""
    parsed = parse_key(value or '')
    if parsed is None:
        return None
    model = ContentType.objects.get_for_id(parsed[0]).model_class()
    if model is None:
        return None
    return access.viewable(model, request.user).filter(pk=parsed[1]).first()


def may_add(user, objects):
    """
    True when the user's `add` permission covers every one of these new
    objects. Checked after saving, inside the transaction, as NetBox's own
    forms do: a permission can depend on any field.
    """
    pks = {obj.pk for obj in objects}
    return not pks or type(objects[0]).objects.restrict(user, 'add').filter(pk__in=pks).count() == len(pks)
