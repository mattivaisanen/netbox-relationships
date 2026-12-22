from django.contrib import messages
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import View

from netbox.views import generic
from utilities.forms import restrict_form_fields
from utilities.query import count_related
from utilities.views import ConditionalLoginRequiredMixin, get_viewname, register_model_view

from . import access, filtersets, forms, impact, servicemap, settings, tables, tabs
from .choices import ImpactChoices
from .constants import COMMON_TYPES, MANUAL
from .graph import EDGE_FIELDS, key, note_of, parse_key, resolve
from .models import EdgeIndex, LogicalService, NetworkTier, Relationship, RelationshipRule, RelationshipType

#
# Relationship types
#


def _counted(queryset):
    """Relationship types with the count their table shows."""
    return queryset.annotate(relationship_count=count_related(Relationship, 'type'))


@register_model_view(RelationshipType, 'list', path='', detail=False)
class RelationshipTypeListView(generic.ObjectListView):
    queryset = _counted(RelationshipType.objects.prefetch_related('source_types', 'target_types', 'tags'))
    filterset = filtersets.RelationshipTypeFilterSet
    filterset_form = forms.RelationshipTypeFilterForm
    table = tables.RelationshipTypeTable


@register_model_view(RelationshipType)
class RelationshipTypeView(generic.ObjectView):
    queryset = RelationshipType.objects.all()

    def get_extra_context(self, request, instance):
        relationships = Relationship.objects.restrict(request.user, 'view').filter(type=instance)
        table = tables.RelationshipTable(relationships[:25], exclude=('type',))
        table.configure(request)
        return {'relationship_count': relationships.count(), 'relationships_table': table}


@register_model_view(RelationshipType, 'add', detail=False)
@register_model_view(RelationshipType, 'edit')
class RelationshipTypeEditView(generic.ObjectEditView):
    queryset = RelationshipType.objects.all()
    form = forms.RelationshipTypeForm


@register_model_view(RelationshipType, 'delete')
class RelationshipTypeDeleteView(generic.ObjectDeleteView):
    queryset = RelationshipType.objects.all()


@register_model_view(RelationshipType, 'bulk_import', path='import', detail=False)
class RelationshipTypeBulkImportView(generic.BulkImportView):
    queryset = RelationshipType.objects.all()
    model_form = forms.RelationshipTypeImportForm


@register_model_view(RelationshipType, 'bulk_edit', path='edit', detail=False)
class RelationshipTypeBulkEditView(generic.BulkEditView):
    queryset = _counted(RelationshipType.objects.all())
    filterset = filtersets.RelationshipTypeFilterSet
    table = tables.RelationshipTypeTable
    form = forms.RelationshipTypeBulkEditForm


@register_model_view(RelationshipType, 'bulk_delete', path='delete', detail=False)
class RelationshipTypeBulkDeleteView(generic.BulkDeleteView):
    queryset = _counted(RelationshipType.objects.all())
    filterset = filtersets.RelationshipTypeFilterSet
    table = tables.RelationshipTypeTable


#
# Relationships
#

@register_model_view(Relationship, 'list', path='', detail=False)
class RelationshipListView(generic.ObjectListView):
    queryset = Relationship.objects.select_related('type', 'source_type', 'target_type').prefetch_related('tags')
    filterset = filtersets.RelationshipFilterSet
    filterset_form = forms.RelationshipFilterForm
    table = tables.RelationshipTable


@register_model_view(Relationship)
class RelationshipView(generic.ObjectView):
    queryset = Relationship.objects.select_related('type')

    def get_extra_context(self, request, instance):
        visible = access.visible_keys(request.user, access.ends_of([instance]))
        return {
            'title': access.relationship_name(instance, request.user),
            'hide_source': (instance.source_type_id, instance.source_id) not in visible,
            'hide_target': (instance.target_type_id, instance.target_id) not in visible,
        }


@register_model_view(Relationship, 'add', detail=False)
@register_model_view(Relationship, 'edit')
class RelationshipEditView(generic.ObjectEditView):
    queryset = Relationship.objects.all()
    form = forms.RelationshipForm


@register_model_view(Relationship, 'delete')
class RelationshipDeleteView(generic.ObjectDeleteView):
    queryset = Relationship.objects.all()


@register_model_view(Relationship, 'bulk_import', path='import', detail=False)
class RelationshipBulkImportView(generic.BulkImportView):
    queryset = Relationship.objects.all()
    model_form = forms.RelationshipImportForm


@register_model_view(Relationship, 'bulk_edit', path='edit', detail=False)
class RelationshipBulkEditView(generic.BulkEditView):
    queryset = Relationship.objects.all()
    filterset = filtersets.RelationshipFilterSet
    table = tables.RelationshipTable
    form = forms.RelationshipBulkEditForm


@register_model_view(Relationship, 'bulk_delete', path='delete', detail=False)
class RelationshipBulkDeleteView(generic.BulkDeleteView):
    queryset = Relationship.objects.all()
    filterset = filtersets.RelationshipFilterSet
    table = tables.RelationshipTable


#
# Logical services
#

@register_model_view(LogicalService, 'list', path='', detail=False)
class LogicalServiceListView(generic.ObjectListView):
    queryset = LogicalService.objects.select_related('parent', 'tenant').prefetch_related('tags')
    filterset = filtersets.LogicalServiceFilterSet
    filterset_form = forms.LogicalServiceFilterForm
    table = tables.LogicalServiceTable


@register_model_view(LogicalService)
class LogicalServiceView(generic.ObjectView):
    queryset = LogicalService.objects.select_related('parent', 'tenant')

    def get_extra_context(self, request, instance):
        children = LogicalService.objects.restrict(request.user, 'view').filter(parent=instance)
        table = tables.LogicalServiceTable(children, exclude=('parent',))
        table.configure(request)
        return {'children_table': table}


@register_model_view(LogicalService, 'add', detail=False)
@register_model_view(LogicalService, 'edit')
class LogicalServiceEditView(generic.ObjectEditView):
    queryset = LogicalService.objects.all()
    form = forms.LogicalServiceForm


@register_model_view(LogicalService, 'delete')
class LogicalServiceDeleteView(generic.ObjectDeleteView):
    queryset = LogicalService.objects.all()


@register_model_view(LogicalService, 'bulk_import', path='import', detail=False)
class LogicalServiceBulkImportView(generic.BulkImportView):
    queryset = LogicalService.objects.all()
    model_form = forms.LogicalServiceImportForm


@register_model_view(LogicalService, 'bulk_edit', path='edit', detail=False)
class LogicalServiceBulkEditView(generic.BulkEditView):
    queryset = LogicalService.objects.all()
    filterset = filtersets.LogicalServiceFilterSet
    table = tables.LogicalServiceTable
    form = forms.LogicalServiceBulkEditForm


@register_model_view(LogicalService, 'bulk_delete', path='delete', detail=False)
class LogicalServiceBulkDeleteView(generic.BulkDeleteView):
    queryset = LogicalService.objects.all()
    filterset = filtersets.LogicalServiceFilterSet
    table = tables.LogicalServiceTable


#
# Network tiers
#

@register_model_view(NetworkTier, 'list', path='', detail=False)
class NetworkTierListView(generic.ObjectListView):
    queryset = NetworkTier.objects.prefetch_related('roles', 'tags')
    filterset = filtersets.NetworkTierFilterSet
    filterset_form = forms.NetworkTierFilterForm
    table = tables.NetworkTierTable
    template_name = 'netbox_relationships/networktier_list.html'


@register_model_view(NetworkTier)
class NetworkTierView(generic.ObjectView):
    queryset = NetworkTier.objects.prefetch_related('roles')


@register_model_view(NetworkTier, 'add', detail=False)
@register_model_view(NetworkTier, 'edit')
class NetworkTierEditView(generic.ObjectEditView):
    queryset = NetworkTier.objects.all()
    form = forms.NetworkTierForm


@register_model_view(NetworkTier, 'delete')
class NetworkTierDeleteView(generic.ObjectDeleteView):
    queryset = NetworkTier.objects.all()


@register_model_view(NetworkTier, 'bulk_import', path='import', detail=False)
class NetworkTierBulkImportView(generic.BulkImportView):
    queryset = NetworkTier.objects.all()
    model_form = forms.NetworkTierImportForm


@register_model_view(NetworkTier, 'bulk_delete', path='delete', detail=False)
class NetworkTierBulkDeleteView(generic.BulkDeleteView):
    queryset = NetworkTier.objects.all()
    filterset = filtersets.NetworkTierFilterSet
    table = tables.NetworkTierTable


#
# Relationship rules
#

@register_model_view(RelationshipRule, 'list', path='', detail=False)
class RelationshipRuleListView(generic.ObjectListView):
    queryset = RelationshipRule.objects.select_related('type', 'source_type').prefetch_related('rule_targets', 'tags')
    filterset = filtersets.RelationshipRuleFilterSet
    filterset_form = forms.RelationshipRuleFilterForm
    table = tables.RelationshipRuleTable


@register_model_view(RelationshipRule)
class RelationshipRuleView(generic.ObjectView):
    queryset = RelationshipRule.objects.select_related('type', 'source_type')

    def get_extra_context(self, request, instance):
        from . import rules

        model = instance.source_type.model_class()
        matching = rules.matches(instance)
        if model is not None and hasattr(matching, 'restrict'):
            matching = matching.restrict(request.user, 'view')
        count = matching.count() if model is not None else 0
        list_url = None
        if model is not None and not instance.scope_rows.exists():
            # Only a filter: the list view shows exactly what the rule picks.
            try:
                list_url = reverse(get_viewname(model, 'list'))
                query = rules._query(instance.source_filter).urlencode()
                list_url = f'{list_url}?{query}' if query else list_url
            except NoReverseMatch:
                pass  # a type without a list page
        # Scope rows by kind, in the order they were added: [(kind name, [{'object' (None: deleted), 'hidden'}])].
        scope_rows = list(instance.scope_rows.select_related('object_type').order_by('pk'))
        targets = list(instance.rule_targets.select_related('target_type'))
        visible = access.visible_keys(request.user, {(row.object_type_id, row.object_id) for row in scope_rows} | {
            (row.target_type_id, row.target_id) for row in targets})
        include, exclude = {}, {}
        for row in scope_rows:
            row_model = row.object_type.model_class()
            kind = str(row_model._meta.verbose_name).capitalize() if row_model else row.object_type.model
            (exclude if row.exclude else include).setdefault(kind, []).append({
                'object': row.object, 'hidden': (row.object_type_id, row.object_id) not in visible,
            })
        return {
            'scope_include': list(include.items()),
            'scope_exclude': list(exclude.items()),
            'match_count': count,
            'matches': list(matching[:20]) if model is not None else [],
            'list_url': list_url,
            'targets': [{'object': row.target, 'hidden': (row.target_type_id, row.target_id) not in visible}
                        for row in targets if row.target is not None],
            'link_count': EdgeIndex.objects.filter(
                origin=rules.RULE, owner_type=ContentType.objects.get_for_model(instance), owner_id=instance.pk,
            ).count(),
        }


@register_model_view(RelationshipRule, 'add', detail=False)
@register_model_view(RelationshipRule, 'edit')
class RelationshipRuleEditView(generic.ObjectEditView):
    queryset = RelationshipRule.objects.all()
    template_name = 'netbox_relationships/relationshiprule_edit.html'
    # Redrawn when an object type changes; draws the scope rows too.
    htmx_template_name = 'netbox_relationships/inc/rule_form.html'
    form = forms.RelationshipRuleForm


@register_model_view(RelationshipRule, 'delete')
class RelationshipRuleDeleteView(generic.ObjectDeleteView):
    queryset = RelationshipRule.objects.all()


@register_model_view(RelationshipRule, 'bulk_edit', path='edit', detail=False)
class RelationshipRuleBulkEditView(generic.BulkEditView):
    queryset = RelationshipRule.objects.all()
    filterset = filtersets.RelationshipRuleFilterSet
    table = tables.RelationshipRuleTable
    form = forms.RelationshipRuleBulkEditForm


@register_model_view(RelationshipRule, 'bulk_delete', path='delete', detail=False)
class RelationshipRuleBulkDeleteView(generic.BulkDeleteView):
    queryset = RelationshipRule.objects.all()
    filterset = filtersets.RelationshipRuleFilterSet
    table = tables.RelationshipRuleTable


#
# Impact analysis and service map
#

class _PermissionView(View):
    #: The permission every method of the view needs.
    permission = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.has_perm(self.permission):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class PluginView(ConditionalLoginRequiredMixin, _PermissionView):
    """Base of the pages that are not NetBox's generic views: sign in first, then the permission."""


def _objects_from(request, param='object'):
    """(ct, pk) pairs from repeated ?object=<ct>:<pk> parameters."""
    found = []
    for value in request.GET.getlist(param):
        parsed = parse_key(value)
        if parsed and parsed not in found:
            found.append(parsed)
    return found


class ImpactView(PluginView):
    """Pick objects, see what fails with them. Everything travels in the URL, so a result can be shared."""
    permission = 'netbox_relationships.view_relationship'
    template_name = 'netbox_relationships/impact.html'

    def get(self, request):
        objects = _objects_from(request)
        add_form = forms.ImpactAddForm(request.GET or None)
        # "Add" resolves a type and a name to one more object.
        if add_form.is_valid() and add_form.cleaned_data.get('object_type') and add_form.cleaned_data.get('name'):
            content_type = add_form.cleaned_data['object_type']
            name = add_form.cleaned_data['name'].strip()
            match = self._find(request, content_type, name)
            if match is None:
                messages.warning(request, _('No {type} named "{name}".').format(type=content_type.name, name=name))
            elif (content_type.pk, match.pk) not in objects:
                objects.append((content_type.pk, match.pk))
            add_form = forms.ImpactAddForm()

        scenario = 'maintenance' if request.GET.get('scenario') == 'maintenance' else 'failure'
        planned = request.GET.get('planned')
        include_planned = settings.get('include_planned_in_impact') if planned is None else planned == 'on'
        result = impact.analyse(request.user, objects, include_planned=include_planned) if objects else None
        keys = [key(*obj) for obj in objects]
        return render(request, self.template_name, {
            'add_form': add_form,
            'object_keys': keys,
            'scenario': scenario,
            'include_planned': include_planned,
            'result': result,
            'query': '&'.join(f'object={k}' for k in keys),
        })

    @staticmethod
    def _find(request, content_type, name):
        """The object of this type the user may view, by name, label (cables) or ID; or None."""
        model = content_type.model_class()
        if model is None:
            return None  # the type of a plugin that is no longer installed
        queryset = access.viewable(model, request.user)
        # Real columns only: a plugin's reverse relation can also be called "name".
        fields = {field.name for field in model._meta.concrete_fields}
        match = None
        if 'name' in fields:
            match = queryset.filter(name__iexact=name).first()
        if match is None and 'label' in fields:
            # Cables have a label, not a name.
            match = queryset.filter(label__iexact=name).first()
        number = name.lstrip('#')
        if match is None and number.isdecimal() and len(number) < 19:
            # "#12" or "12": by ID, as NetBox shows unlabelled cables (bigint at most).
            match = queryset.filter(pk=int(number)).first()
        return match


class GapsView(PluginView):
    """Where NetBox data is missing for automatic links (see gaps.py)."""
    permission = 'netbox_relationships.view_relationship'
    template_name = 'netbox_relationships/gaps.html'

    def get(self, request):
        from . import gaps, gateways

        paths, paths_total = gaps.incomplete_paths(request.user)
        prefixes, prefixes_total = gaps.prefixes_without_gateway(request.user)
        devices, devices_total = gaps.undirected_devices(request.user)
        return render(request, self.template_name, {
            'paths': paths, 'paths_total': paths_total,
            'prefixes': prefixes, 'prefixes_total': prefixes_total,
            'devices': devices, 'devices_total': devices_total,
            'gateway_tag': gateways.tag_slug(),
            'limit': gaps.LIMIT,
        })


class ServiceMapView(PluginView):
    """Logical services and what they stand on, one band per layer."""
    permission = 'netbox_relationships.view_logicalservice'
    template_name = 'netbox_relationships/servicemap.html'

    def get(self, request):
        service = None
        if request.GET.get('service'):
            if not request.GET['service'].isdecimal():
                raise Http404
            service = get_object_or_404(
                LogicalService.objects.restrict(request.user, 'view'), pk=request.GET['service'])
        # The impact overlay shows what the impact page shows, so it needs the same permission.
        failed = _objects_from(request, 'failed') if request.user.has_perm(ImpactView.permission) else []
        states, result = {}, None
        if failed:
            result = impact.analyse(request.user, failed)
            for node in result['failed'] + result['affected']:
                states[parse_key(node['id'])] = node.get('state', 'failed')
        data = servicemap.build(request.user, service=service, states=states)
        return render(request, self.template_name, {
            'map': data,
            'service': service,
            'services': LogicalService.objects.restrict(request.user, 'view').filter(parent__isnull=True),
            'result': result,
            'failed_query': '&'.join(f'failed={key(*obj)}' for obj in failed),
            'object_query': '&'.join(f'object={key(*obj)}' for obj in failed),
        })


#
# Adding several relationships at once
#

def _object_from(request, value):
    """The object behind "<ct>:<pk>" if the user may view it, else None."""
    parsed = parse_key(value or '')
    if parsed is None:
        return None
    model = ContentType.objects.get_for_id(parsed[0]).model_class()
    if model is None:
        return None
    return access.viewable(model, request.user).filter(pk=parsed[1]).first()


def _may_add(user, objects):
    """
    True when the user's `add` permission covers every one of these new
    objects. Checked after saving, inside the transaction, as NetBox's own
    forms do: a permission can depend on any field.
    """
    pks = {obj.pk for obj in objects}
    return not pks or type(objects[0]).objects.restrict(user, 'add').filter(pk__in=pks).count() == len(pks)


class RelationshipAddManyView(PluginView):
    """
    Links one object to several others in one go: "this object needs these"
    or "these need this object". One relationship per other object, all in
    one transaction (and one change log request).
    """
    permission = 'netbox_relationships.add_relationship'
    template_name = 'netbox_relationships/relationship_add_many.html'

    def _context(self, request):
        obj = _object_from(request, request.GET.get('object') or request.POST.get('object'))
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
            messages.warning(request, _('Open this page from an object: its Relationships card or tab.'))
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
                if not errors and not _may_add(request.user, created):
                    errors.append(_('Your permissions do not allow adding these relationships.'))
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
            messages.info(request, _('Already linked, left as they are: {names}').format(names=', '.join(skipped)))
        return redirect(safe_return_url(request, obj))


def safe_return_url(request, obj):
    """The return_url parameter when it is a local path, else the object's page."""
    url = request.GET.get('return_url') or request.POST.get('return_url')
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts=None) and url.startswith('/'):
        return url
    return obj.get_absolute_url()


#
# Every link, manual and derived
#

class LinkListView(PluginView):
    """
    Every link in the index, hand-made and worked out from NetBox, with its
    origin. Read only: hand-made links are edited from Relationships, the
    others by changing the NetBox data they come from.
    """
    permission = 'netbox_relationships.view_relationship'
    template_name = 'netbox_relationships/link_list.html'
    per_page = 50

    def get(self, request):
        links = access.limit_links(EdgeIndex.objects.all(), request.user)
        queryset = links.order_by('origin', 'pk')
        origin = request.GET.get('origin')
        if origin:
            queryset = queryset.filter(origin=origin)
        impacting = request.GET.get('impact')
        if impacting in ('hard', 'soft', 'none'):
            queryset = queryset.filter(impact=impacting)
        counts = dict(links.values_list('origin').annotate(n=Count('pk')).values_list('origin', 'n'))
        page = Paginator(queryset.values(*EDGE_FIELDS), self.per_page).get_page(request.GET.get('page'))
        rows = list(page.object_list)
        ends = {(r['source_type_id'], r['source_id']) for r in rows}
        ends |= {(r['target_type_id'], r['target_id']) for r in rows}
        nodes = resolve(request.user, ends)
        shown = [{
            'source': nodes[(r['source_type_id'], r['source_id'])],
            'target': nodes[(r['target_type_id'], r['target_id'])],
            'label': r['label'], 'note': note_of(r, nodes), 'symmetric': r['symmetric'],
            'impact': tabs.choice(ImpactChoices, r['impact']),
            'group': r['group'], 'group_min': r['group_min'], 'link_count': r['link_count'],
            'manual': r['origin'] == MANUAL, 'origin': tabs.ORIGIN_LABELS.get(r['origin'], r['origin']),
            'relationship_id': r['relationship_id'],
        } for r in rows]
        origins = sorted(
            ((value, tabs.ORIGIN_LABELS.get(value, value), n) for value, n in counts.items()),
            key=lambda item: (item[0] != MANUAL, str(item[1])),
        )
        query = request.GET.copy()
        query.pop('page', None)
        return render(request, self.template_name, {
            'links': shown, 'page': page, 'origins': origins, 'origin': origin, 'impact': impacting,
            'total': sum(counts.values()), 'query': query.urlencode(),
            'can_rebuild': request.user.has_perm('netbox_relationships.change_relationship'),
        })


class RebuildIndexView(PluginView):
    """
    Queues a full rebuild of the index (the nightly job, run now). It runs
    in NetBox's background worker, not in this request: on a large NetBox a
    rebuild can take longer than the web server waits for a response.
    """
    permission = 'netbox_relationships.change_relationship'

    def post(self, request):
        from .jobs import RebuildRelationshipIndexJob, rebuild_waiting

        # One at a time: a second click while a rebuild waits or runs adds nothing.
        # (The nightly run sits there as "scheduled" and doesn't count.)
        if not rebuild_waiting():
            RebuildRelationshipIndexJob.enqueue(user=request.user)
            messages.success(request, _(
                'Rebuild started in the background. Reload this page in a moment to see the links.'
            ))
        else:
            messages.info(request, _('A rebuild is already waiting or running.'))
        return redirect('plugins:netbox_relationships:link_list')


class AddCommonTypesView(PluginView):
    """Creates the optional common relationship types that don't exist yet. Never changes existing ones."""
    permission = 'netbox_relationships.add_relationshiptype'

    def post(self, request):
        added = []
        with transaction.atomic():
            for name, slug, forward, backward, category, impact_value, symmetric, color in COMMON_TYPES:
                if RelationshipType.objects.filter(Q(slug=slug) | Q(name=name)).exists():
                    continue
                rtype = RelationshipType(
                    name=name, slug=slug, forward_label=forward, reverse_label=backward, category=category,
                    impact=impact_value, symmetric=symmetric, allow_cycles=symmetric, color=color,
                )
                rtype.full_clean()
                rtype.save()
                added.append(rtype)
            allowed = _may_add(request.user, added)
            if not allowed:
                transaction.set_rollback(True)
        if not allowed:
            messages.error(request, _('Your permissions do not allow adding these relationship types.'))
        elif added:
            messages.success(request, _('Added: {names}').format(names=', '.join(str(rtype) for rtype in added)))
        else:
            messages.info(request, _('All common types are already there.'))
        return redirect('plugins:netbox_relationships:relationshiptype_list')


class RuleScopeRowView(PluginView):
    """
    One scope row of the rule form (HTMX): a new, empty row, or a row
    redrawn after its mode or kind changed. Objects already picked stay when
    only the mode changes.
    """
    permission = 'netbox_relationships.view_relationshiprule'
    def get(self, request):
        source = request.GET.get('source_type', '')
        content_type = forms.linkable_type(source)
        model = content_type.model_class() if content_type is not None else None
        exclude = request.GET.get('scope_mode') == forms.SCOPE_EXCLUDE
        label = request.GET.get('scope_kind', '')
        values = []
        for name in request.GET:
            parsed = forms.parse_scope_field(name)
            if parsed and parsed[0] == label:
                values += [pk for pk in request.GET.getlist(name) if pk.isdecimal()]
        form = forms.ScopeRowForm(model=model, exclude=exclude, label=label, values=values)
        restrict_form_fields(form, request.user)
        return render(request, 'netbox_relationships/inc/rule_scope_row.html', {
            'exclude': form.exclude, 'label': form.label, 'picker': form.picker, 'kind_groups': form.kind_groups,
        })


class RuleScopePreviewView(PluginView):
    """
    The rule form's Result (HTMX): what the scope rows and filter in the
    address pick right now, without saving anything.
    """
    permission = 'netbox_relationships.view_relationshiprule'
    LIMIT = 15

    def get(self, request):
        from . import rules
        from .scope import Scope

        source = request.GET.get('source_type', '')
        # Only types a rule can pick, as in the form and the REST API.
        content_type = forms.linkable_type(source)
        model = content_type.model_class() if content_type is not None else None
        context = {'model': model}
        if model is not None:
            rows = []
            for name in request.GET:
                parsed = forms.parse_scope_field(name)
                if not parsed:
                    continue
                label, exclude = parsed
                kind_model = forms._model_of(label)
                pks = [pk for pk in request.GET.getlist(name) if pk.isdecimal()]
                if kind_model is not None and pks:
                    visible = {obj.pk: obj for obj in access.viewable(kind_model, request.user).filter(pk__in=pks)}
                    # None for a hidden object: it picks nothing, so the result shrinks instead of widening.
                    rows += [(label, visible.get(int(pk)), exclude) for pk in pks]
            text = request.GET.get('source_filter', '')
            error = rules.filter_error(model, text)
            scope = Scope(model, rows, None if error else rules.filtered(model, text))
            found = scope.queryset(model.objects.all())
            found = found.filter(pk__in=access.viewable(model, request.user))
            context.update({
                'filter_error': error,
                'count': found.count(),
                'objects': list(found[:self.LIMIT]),
                'everything': not rows and not text.strip(),
            })
        return render(request, 'netbox_relationships/inc/rule_scope_result.html', context)
