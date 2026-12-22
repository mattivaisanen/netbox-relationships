"""
Keeps the edge index current. Connected from NetBoxRelationshipsConfig.ready().

- A relationship saved or deleted rewrites its own index row.
- A relationship type saved rewrites the labels of its rows, and works the
  links of the rules that use it out again.
- Saving or deleting a NetBox object an edge provider watches (a VM, a
  cable termination, ...) refreshes that provider's rows for the owners
  it affects.
- Deleting an object first deletes its relationships and every index row
  that touches it. The relationships are deleted as part of the outer
  delete (same `origin`), so the change log records them and
  netbox-change-approval treats them as part of that one delete.
- Network links depend on the whole network (gateways, cables, tiers), so
  saving or deleting a cable, interface, device, IP address or network
  tier works all of them out again once the change is committed, once per
  transaction (edges.refresh_network() writes only the difference).
- Rules: saving a rule or its targets works its links out again; saving
  any object, or tagging it, re-checks that object against the rules for
  its type (rules.py).
- After `manage.py migrate` the whole index is rebuilt, but only when this
  plugin's migrations ran or the index is empty: netbox-docker runs migrate
  on every start, and a restart shouldn't pay for a full rebuild.
"""
import logging

from django.apps import apps
from django.db import DatabaseError, models, router, transaction
from django.db.models.deletion import Collector
from django.db.models.signals import m2m_changed, post_delete, post_migrate, post_save, pre_delete, pre_migrate

from . import edges, jobs, rules, settings
from .derived import PROVIDERS
from .models import (
    EdgeIndex,
    LogicalService,
    NetworkTier,
    Relationship,
    RelationshipRule,
    RelationshipType,
    RuleScope,
    RuleTarget,
)

logger = logging.getLogger('netbox_relationships.signals')

#: Apps whose objects never have relationships; their deletes are skipped
#: without a query (change log, sessions, caches, ...).
#: Apps whose objects never get rules or links. 'migrations' is Django's own
#: migration record: checking it mid-migrate would query tables not made yet.
_SKIP_APPS = {
    'admin', 'auth', 'contenttypes', 'sessions', 'core', 'extras', 'users', 'django_rq', 'taggit', 'migrations',
}

#: Keeps receivers alive: Django holds signal receivers weakly.
_receivers = []

APP_LABEL = 'netbox_relationships'

#: True while `manage.py migrate` runs (pre_migrate to post_migrate). Other
#: apps' migrations can save NetBox objects while this plugin's tables are
#: missing or half migrated, so saves are not looked at then; `_missed`
#: remembers that one was skipped, and post_migrate rebuilds the index.
_migrating = False
_missed = False


def _skip_while_migrating():
    """True (and remembered) when a save must be skipped because migrate is running."""
    global _missed
    if _migrating:
        _missed = True
    return _migrating


def _uid(what):
    """A dispatch_uid in the shared '<app_label>:<what>' form."""
    return f'{APP_LABEL}:{what}'


def _historical(model):
    """
    True for the stand-in models a migration builds from its history
    (RunPython code). They can be saved while tables are half migrated, so
    no receiver here should query anything for them.
    """
    return model.__module__ == '__fake__'


def _relationship_saved(sender, instance, **kwargs):
    edges.sync_relationship(instance)


def _relationship_deleted(sender, instance, **kwargs):
    edges.drop_relationship(instance.pk)


def _type_saved(sender, instance, created, **kwargs):
    if created:
        return
    edges.sync_type(instance)
    # Links made by rules copy the type's labels and impact too.
    for rule_pk in RelationshipRule.objects.filter(type=instance).values_list('pk', flat=True):
        schedule_rule_refresh(rule_pk)


def _tiers_changed(sender, **kwargs):
    """Tiers or their roles changed: redo the network links once, after commit."""
    if kwargs.get('action', 'post_').startswith('pre_'):
        return
    schedule_network_refresh()


def _run_network_refresh():
    """
    Hand the refresh to NetBox's background worker, or run it here when
    refresh_in_background is off or the job queue can't be reached.
    """
    if settings.get('refresh_in_background'):
        try:
            jobs.queue_network_refresh(settings.get('refresh_delay'))
            return
        except Exception:
            logger.exception('Could not queue a network refresh; running it now instead')
    try:
        edges.refresh_network()
    except Exception:
        # Never break a NetBox save over the index; the nightly rebuild fixes it.
        logger.exception('Could not refresh the network links')


def schedule_network_refresh():
    """
    Work out the network links again once the current transaction commits,
    however many cables, interfaces or addresses it changed (a bulk import
    is one refresh, not one per row). A rolled back transaction drops it.
    """
    connection = transaction.get_connection()
    if any(func is _run_network_refresh for _sids, func, *_rest in connection.run_on_commit):
        return
    transaction.on_commit(_run_network_refresh)


#: Rules to work out again when the current transaction commits. A rule
#: saved with its targets and scope rows is refreshed once, not per row.
_pending_rules = set()


def _run_rule_refreshes():
    pks = set(_pending_rules)
    _pending_rules.clear()
    for rule in RelationshipRule.objects.filter(pk__in=pks).select_related('type', 'source_type'):
        try:
            rules.refresh_rule(rule)
        except Exception:
            logger.exception('Could not refresh the links of rule %s', rule)


def schedule_rule_refresh(rule_pk):
    """Work out one rule's links again once the current transaction commits."""
    connection = transaction.get_connection()
    queued = any(func is _run_rule_refreshes for _sids, func, *_rest in connection.run_on_commit)
    if not queued:
        # Nothing queued in this transaction: what is left over is from one rolled back.
        _pending_rules.clear()
    # An empty set with a refresh queued: that refresh already ran (its callback
    # can stay listed in tests), so queue another.
    schedule = not queued or not _pending_rules
    # Added before on_commit(): outside a transaction it runs the refresh right away.
    _pending_rules.add(rule_pk)
    if schedule:
        transaction.on_commit(_run_rule_refreshes)


def _rule_saved(sender, instance, **kwargs):
    schedule_rule_refresh(instance.pk)


def _rule_deleted(sender, instance, **kwargs):
    rules.drop_rule(instance)


def _rule_part_changed(sender, instance, **kwargs):
    """A target or scope row of a rule was added, changed or removed."""
    schedule_rule_refresh(instance.rule_id)


def _object_saved(sender, instance, raw=False, **kwargs):
    """Any object saved: re-check it against the rules for its type (one query when there are none)."""
    if raw or _historical(sender) or sender._meta.app_label in _SKIP_APPS or _skip_while_migrating():
        return
    if sender._meta.app_label == APP_LABEL and sender is not LogicalService:
        return
    try:
        # A savepoint: a failed query here must not break the save it follows.
        with transaction.atomic():
            rules.refresh_object(instance)
    except Exception:
        logger.exception('Could not check relationship rules for %r', instance)


def _tags_changed(sender, instance, action=None, **kwargs):
    """
    Tags added to or removed from an object (taggit sends m2m_changed, not
    a save): it may start or stop matching a rule, and tags on interfaces
    (uplink, downlink) and IP addresses (gateway) can turn network links.
    """
    if not action or not action.startswith('post_') or not hasattr(instance, '_meta') or _historical(type(instance)):
        return
    if _skip_while_migrating():
        return
    try:
        with transaction.atomic():  # savepoint, as in _object_saved
            rules.refresh_object(instance)
        if instance._meta.label_lower in ('dcim.interface', 'ipam.ipaddress'):
            schedule_network_refresh()
    except Exception:
        logger.exception('Could not check relationship links after a tag change')


def _object_deleting(sender, instance, origin=None, **kwargs):
    """Before an object is deleted: drop its relationships, edges and rule targets."""
    if instance.pk is None or not isinstance(instance.pk, int):
        return  # index rows hold integer ids only
    try:
        # A savepoint: with this plugin's tables not (fully) migrated yet, as
        # when another app's migration deletes rows, the delete goes on without us.
        with transaction.atomic():
            _drop_links_of(instance, origin)
    except DatabaseError:
        if _migrating:
            # Expected while this plugin's own migrations have not run yet.
            logger.warning('Relationships of %r not checked: tables not migrated yet', instance)
        else:
            logger.exception('Could not drop the relationships of %r', instance)


def _drop_links_of(instance, origin):
    from django.contrib.contenttypes.models import ContentType
    from django.db.models import Q

    ct = ContentType.objects.get_for_model(instance)
    # A rule that pointed at it loses that target (its links go with the edges below).
    RuleTarget.objects.filter(target_type=ct, target_id=instance.pk).delete()
    # A rule scoped by it keeps the row (so it shrinks, never widens) and is worked out again.
    for rule_pk in RuleScope.objects.filter(object_type=ct, object_id=instance.pk).values_list('rule_id', flat=True):
        schedule_rule_refresh(rule_pk)
    touching = Q(source_type=ct, source_id=instance.pk) | Q(target_type=ct, target_id=instance.pk)
    if not EdgeIndex.objects.filter(touching | Q(owner_type=ct, owner_id=instance.pk)).exists():
        return
    relationships = list(Relationship.objects.filter(touching))
    if relationships:
        # Delete them as Model.delete() would (signals, change log), but
        # with the outer delete's origin: netbox-change-approval then sees
        # them as part of deleting `origin`, which was already let through,
        # instead of as separate deletes that each need approval.
        if not isinstance(origin, models.Model):
            origin = instance
        collector = Collector(using=router.db_for_write(Relationship), origin=origin)
        collector.collect(relationships)
        collector.delete()
    edges.forget_object(instance)


def _watched_models():
    """
    Models whose deletes are checked for relationships: every installed
    model except those that never have any (Django internals, NetBox's
    change log and users, this plugin's own tables but LogicalService).
    Reads the app registry only, no database.
    """
    for model in apps.get_models():
        meta = model._meta
        # Proxy models too: deleting through a proxy sends the proxy as sender.
        if meta.app_label in _SKIP_APPS or meta.auto_created:
            continue
        if meta.app_label == APP_LABEL and model is not LogicalService:
            continue
        yield model


def _refresher(provider, owners_of):
    if provider.whole:
        def whole(sender, instance, **kwargs):
            if _skip_while_migrating():
                return
            try:
                if owners_of is None or owners_of(instance):
                    schedule_network_refresh()
            except Exception:
                logger.exception('Could not schedule a network refresh for %r', instance)
        return whole

    def receiver(sender, instance, **kwargs):
        if _skip_while_migrating():
            return
        try:
            edges.refresh(provider, owners_of(instance))
        except Exception:
            # Never break a NetBox save over the index; the nightly rebuild fixes it.
            logger.exception('Could not refresh %s edges for %r', type(provider).__name__, instance)
    return receiver


def connect():
    post_save.connect(_relationship_saved, sender=Relationship, dispatch_uid=_uid('relationship_saved'))
    post_delete.connect(_relationship_deleted, sender=Relationship, dispatch_uid=_uid('relationship_deleted'))
    post_save.connect(_type_saved, sender=RelationshipType, dispatch_uid=_uid('type_saved'))
    post_save.connect(_tiers_changed, sender=NetworkTier, dispatch_uid=_uid('tier_saved'))
    post_delete.connect(_tiers_changed, sender=NetworkTier, dispatch_uid=_uid('tier_deleted'))
    m2m_changed.connect(_tiers_changed, sender=NetworkTier.roles.through, dispatch_uid=_uid('tier_roles'))
    post_save.connect(_rule_saved, sender=RelationshipRule, dispatch_uid=_uid('rule_saved'))
    post_delete.connect(_rule_deleted, sender=RelationshipRule, dispatch_uid=_uid('rule_deleted'))
    for model in (RuleTarget, RuleScope):
        name = model._meta.model_name
        post_save.connect(_rule_part_changed, sender=model, dispatch_uid=_uid(f'{name}_saved'))
        post_delete.connect(_rule_part_changed, sender=model, dispatch_uid=_uid(f'{name}_deleted'))
    # Every model: an object saved may start or stop matching a rule.
    post_save.connect(_object_saved, dispatch_uid=_uid('object_saved_rules'))
    from extras.models import TaggedItem
    m2m_changed.connect(_tags_changed, sender=TaggedItem, dispatch_uid=_uid('tags_changed'))

    # One connection per model, so deletes of Django internals, change log
    # entries and the like never reach the receiver.
    for model in _watched_models():
        pre_delete.connect(_object_deleting, sender=model, dispatch_uid=_uid(f'deleting_{model._meta.label_lower}'))

    for provider in PROVIDERS:
        for label, owners_of in provider.watched():
            model = apps.get_model(label)
            receiver = _refresher(provider, owners_of)
            _receivers.append(receiver)
            uid = f'{type(provider).__name__}_{label}'
            post_save.connect(receiver, sender=model, dispatch_uid=_uid(f'{uid}_save'))
            post_delete.connect(receiver, sender=model, dispatch_uid=_uid(f'{uid}_delete'))


def _needs_rebuild(plan):
    """True when this migrate applied one of our migrations, skipped a save, or the index is empty."""
    if _missed or any(migration.app_label == APP_LABEL for migration, _backwards in plan or ()):
        return True
    return not EdgeIndex.objects.exists()


def _fully_migrated(using):
    """True when every migration of this plugin is applied (the tables match the models)."""
    from django.db import connections
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(connections[using], ignore_no_migrations=True)
    leaves = loader.graph.leaf_nodes(APP_LABEL)
    return all(leaf in loader.applied_migrations for leaf in leaves)


def _migrating_starts(sender, **kwargs):
    global _migrating, _missed
    _migrating, _missed = True, False


def _migrated(sender, using='default', plan=None, **kwargs):
    """Rebuild the index after this plugin's migrations ran, or when it is empty."""
    global _migrating
    _migrating = False
    try:
        if not _fully_migrated(using):
            # A partial migrate (another app only, or up to an older migration):
            # the tables don't match the models yet, so leave the index alone.
            logger.info('netbox_relationships: migrations not fully applied; index rebuild skipped')
            return
        if not _needs_rebuild(plan):
            return
        counts = edges.rebuild()
        logger.info('netbox_relationships: rebuilt the relationship index after migrate: %s', counts)
    except Exception:
        # Never fail a migrate over the index; the nightly job and the command can rebuild it.
        logger.exception('netbox_relationships: could not rebuild the relationship index after migrate')


def connect_post_migrate(app_config):
    pre_migrate.connect(_migrating_starts, sender=app_config, dispatch_uid=_uid('pre_migrate'))
    post_migrate.connect(_migrated, sender=app_config, dispatch_uid=_uid('post_migrate'))
