"""Pages of relationship rules."""
from django.contrib.contenttypes.models import ContentType
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse

from netbox.object_actions import AddObject, BulkDelete, BulkEdit, BulkExport
from netbox.views import generic
from utilities.forms import restrict_form_fields
from utilities.views import get_viewname, register_model_view

from .. import access, filtersets, forms, tables
from ..models import EdgeIndex, RelationshipRule
from .base import PluginView


@register_model_view(RelationshipRule, 'list', path='', detail=False)
class RelationshipRuleListView(generic.ObjectListView):
    queryset = RelationshipRule.objects.select_related('type', 'source_type').prefetch_related('rule_targets', 'tags')
    filterset = filtersets.RelationshipRuleFilterSet
    filterset_form = forms.RelationshipRuleFilterForm
    table = tables.RelationshipRuleTable
    # Only the actions that have a page here.
    actions = (AddObject, BulkExport, BulkEdit, BulkDelete)


@register_model_view(RelationshipRule)
class RelationshipRuleView(generic.ObjectView):
    queryset = RelationshipRule.objects.select_related('type', 'source_type')

    def get_extra_context(self, request, instance):
        from .. import rules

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
        from .. import rules
        from ..scope import Scope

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
                kind_model = forms.scope_model(label)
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
