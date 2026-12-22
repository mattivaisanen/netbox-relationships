"""Adding several relationships at once."""
from django.contrib import messages
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from utilities.forms import restrict_form_fields

from .. import forms, tabs
from ..graph import key
from ..models import Relationship
from .base import PluginView, may_add, object_from


class RelationshipAddManyView(PluginView):
    """
    Links one object to several others in one go: "this object needs these"
    or "these need this object". One relationship per other object, all in
    one transaction (and one change log request).
    """
    permission = 'netbox_relationships.add_relationship'
    template_name = 'netbox_relationships/relationship_add_many.html'

    def _context(self, request):
        obj = object_from(request, request.GET.get('object') or request.POST.get('object'))
        return obj, forms.linkable_type(request.GET.get('target_type') or request.POST.get('target_type'))

    def _render(self, request, form, obj, target_ct):
        return render(request, self.template_name, {
            'form': form, 'obj': obj, 'target_ct': target_ct,
            'object_key': key(ContentType.objects.get_for_model(obj).pk, obj.pk),
            'return_url': safe_return_url(request, obj),
            'version': tabs.asset_version(),
        })

    def get(self, request):
        obj, target_ct = self._context(request)
        if obj is None:
            messages.warning(request, _('Open this page from the Relationships card or tab of an object.'))
            return redirect('plugins:netbox_relationships:relationship_list')
        form = forms.RelationshipAddManyForm(obj=obj, target_ct=target_ct, initial={
            'direction': request.GET.get('direction', 'needs'), 'target_type': target_ct,
        })
        restrict_form_fields(form, request.user)
        return self._render(request, form, obj, target_ct)

    def post(self, request):
        obj, target_ct = self._context(request)
        if obj is None:
            return HttpResponseForbidden()
        form = forms.RelationshipAddManyForm(request.POST, obj=obj, target_ct=target_ct)
        restrict_form_fields(form, request.user)
        if not form.is_valid():
            return self._render(request, form, obj, target_ct)
        data = form.cleaned_data
        created, skipped, errors = [], [], []
        try:
            with transaction.atomic():
                for other in data['targets']:
                    source, target = (obj, other) if data['direction'] == 'needs' else (other, obj)
                    rel = Relationship(
                        type=data['type'], source=source, target=target, status=data['status'],
                        criticality=data['criticality'], impact=data['impact'] or '', label=data['label'],
                        description=data['description'],
                        group=data['group'] if data['redundant'] else '',
                        group_min=(data['group_min'] or 1) if data['redundant'] else 1,
                    )
                    if Relationship.objects.filter(
                            type=rel.type, source_type=rel.source_type, source_id=rel.source_id,
                            target_type=rel.target_type, target_id=rel.target_id).exists():
                        skipped.append(str(other))
                        continue
                    try:
                        rel.full_clean()
                    except ValidationError as error:
                        errors.append(f"{other}: {'; '.join(error.messages)}")
                        continue
                    rel.save()
                    created.append(rel)
                if not errors and not may_add(request.user, created):
                    errors.append(_('You do not have permission to add these relationships.'))
                if errors:
                    raise ValidationError(errors)
        except ValidationError:
            for message in errors:
                form.add_error(None, message)
            return self._render(request, form, obj, target_ct)
        if created:
            messages.success(request, ngettext(
                'Added %(n)d relationship.', 'Added %(n)d relationships.', len(created)) % {'n': len(created)})
        if skipped:
            messages.info(request, _('These objects were already linked and did not change: '
                                     '{names}').format(names=', '.join(skipped)))
        return redirect(safe_return_url(request, obj))


def safe_return_url(request, obj):
    """The return_url parameter when it is a local path, else the object's page."""
    url = request.GET.get('return_url') or request.POST.get('return_url')
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts=None) and url.startswith('/'):
        return url
    return obj.get_absolute_url()
