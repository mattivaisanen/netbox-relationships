# Developer guide

How the plugin is put together, and why.

## Ground rules

- **NetBox 4.7+ only**, through plugin extension points where they exist.
  No monkey-patching. The internals it reads are listed under
  [NetBox internals](#netbox-internals).
- **No dependencies** beyond NetBox. Cytoscape.js 3.30.2 is bundled in
  `assets/` and served by the plugin, so `collectstatic` is not needed.
- **NetBox's own tables are never changed.** Objects are referred to by
  content type and ID. Removing the plugin leaves NetBox working.
- **No database queries at startup.** Form querysets are lazy.

## Module map

| Module | Responsibility |
|---|---|
| `access.py` | What a user may see: objects, relationships and names. Every page and API answer goes through it. |
| `models.py` | `RelationshipType`, `Relationship`, `LogicalService`, `NetworkTier`, `RelationshipRule`, `RuleTarget` and the `EdgeIndex` table. |
| `validation.py` | Checks run by `Relationship.clean()`: allowed types, self links, duplicates, cardinality, loops. |
| `derived.py` | Providers that read links from NetBox data (VM → cluster, cables, power, ...). Each one lists the models it watches. |
| `gateways.py` | Finds gateway addresses (tag, FHRP/VIP role, optional position) and the devices holding them. |
| `topology.py` | One link per cable path with its hops (cables, ports, panels, circuits); direction from tags, circuits, tiers or distance to a gateway. |
| `scope.py` | A rule's scope rows: criteria kinds for devices and VMs, how rows combine. |
| `rules.py` | Rule matching (scope rows plus NetBox filtersets); writes and refreshes rule links. |
| `gaps.py` | The Gaps report: incomplete paths, prefixes without a gateway, undirected devices. |
| `public.py` | Stable read-only functions for other plugins. |
| `paths.py` | "Path to the top" on the Relationships tab: chains, single points of failure, redundant objects. |
| `edges.py` | Writes `EdgeIndex` rows: one relationship, one provider for some objects, or a full rebuild. |
| `signals.py` | Keeps the index current: relationship save/delete, provider-watched models, removal of an object's relationships when it is deleted, and a full rebuild after `migrate` when needed. |
| `integrations.py` | Optional netbox-change-approval support: which relationships still wait for approval. |
| `jobs.py`, `management/commands/` | Nightly rebuild job, queued network refresh job, `rebuild_relationship_index`, `prepare_relationships_uninstall`. |
| `graph.py` | Walks the index around objects and returns nodes and edges the user may see. |
| `impact.py` | Failure propagation and the "why" chain. |
| `servicemap.py` | Sorts a business service's graph into layers. |
| `tabs.py`, `template_content.py` | Tabs, card and Impact button on other models' pages. |
| `assets.py`, `assets/` | Cytoscape.js, `graph.js` (draws the graph, layered layout, export), `addmany.js` (the add-several form) and `graph.css`. |
| `views/`, `forms/` | Pages and forms, one module per subject. Pages outside NetBox's generic views extend `views.base.PluginView`, which checks their permission. |
| `filtersets.py`, `tables.py`, `urls.py`, `navigation.py`, `search.py`, `api/` | Standard NetBox UI and REST API. |
| `settings.py`, `constants.py`, `choices.py`, `lookups.py` | Settings with their checks, fixed lists, choice sets, models by label. |

## The edge index

Graphs and impact analysis never read relationships or NetBox models
directly. They read `EdgeIndex`, one row per link:

- `origin = 'manual'`: a `Relationship`, linked one-to-one.
- any other `origin`: a provider key from `derived.py`. `owner_type` and
  `owner_id` name the object the row was read from, so a change to that
  object replaces only its rows.

Labels, impact, symmetry and colour are copied onto each row, so a walk
needs no joins. Changing a type updates its rows (`edges.sync_type`),
except the impact of relationships that set their own.

Rows also carry a redundancy `group` and `group_min` (see Impact), a
`link_count` (parallel cables folded into one link) and a `note` (a
relationship's label, or the interfaces at both ends of a cable).

The index is a cache. If it is ever wrong, `rebuild_relationship_index`
rebuilds it from scratch; the nightly job does the same.

## Direction

A row always reads source → target as "source needs target". Walking
*down* follows source → target, walking *up* follows target → source.
Symmetric rows are followed both ways in both walks.

## Walking the graph

`graph.walk()` is breadth-first, one level at a time. Each level is one
query: all rows whose near end is in the current frontier, grouped by
content type into `(type = X AND id IN (...)) OR ...`. So the number of
queries grows with depth, not with the number of objects. The walk stops
at `max_depth` or after `max_nodes` objects.

`graph.resolve()` then loads the objects, one query per content type,
restricted to what the user may view. Objects outside that become hidden
placeholders with no name.

## Permissions

The index holds everyone's links, so each query on it for a user goes
through `access.limit_links()`, which leaves out relationships they may not
view. `Filters(user=...)` does this for walks. A user of `None` (`public.py`
without a user) sees everything. `access.visible_keys()` looks up a whole
page of objects at once and remembers the answer for the request.

Leaving links out can make an impact result look better than it is, so
`impact.analyse()` sets `hidden_links` when any exist.

`str(relationship)` holds both names. NetBox itself shows it in the change
log and on delete pages, where it is not limited.

## Network topology

`topology.Network` reads every enabled interface with a complete
`CablePath` and makes one `Link` per interface pair. A link's `hops` are
every node on the path (cables, front/rear ports, their patch panels,
circuits), stored in `EdgeIndex.hops` (array, GIN index) so impact can find
links through a failed cable or panel with one `hops && [...]` query.
Each stack member is its own node; `Network.group()` maps members to their chassis for distance and tiers, and `NetworkProvider` copies each member's uplinks to the other members (with that member as the first hop).

`Network.measure()` runs a breadth-first search from the gateway devices
(`gateways.anchor_nodes()`) over active links, then over planned ones.
`direction()` decides each link in this order: interface tags, circuits,
tiers (both ends tiered), distance to a gateway, tiers with endpoints,
else plain *connects to*.

`NetworkProvider` is a *whole* provider: any change it watches schedules
one `edges.refresh_network()`, which rebuilds the network in memory and
writes only the difference. The refresh runs in `jobs.RefreshNetworkJob`
(`refresh_delay` seconds after the commit, one queued job at a time) or
inline when `refresh_in_background` is off.

## Rules

`scope.Scope` turns a rule's `RuleScope` rows into a queryset: one
subquery per criterion kind (OR inside, AND across), picked objects added,
excludes removed last. A row whose object was deleted matches nothing.
Rule saves and target/scope row changes queue one refresh per rule on
commit (`signals.schedule_rule_refresh`).

`rules.py` resolves a rule's filter through the source model's NetBox
filterset (`registry['filtersets']`). Rows carry origin `rule` and the
rule's pk as owner. A save of any object re-checks only that object
against enabled rules of its type; saving a rule, or its relationship type,
rewrites that rule's rows.

Targets and scope rows are part of the rule's `serialize_object()`, so its
change log has them. NetBox writes the log when the rule is saved: an edit
saves the rows first, and `rules.log_new_rule()` adds them to the entry of a
new rule.

## Impact

`impact.analyse()` walks *up* from the failed objects over rows with impact
`hard` or `soft`. States only get worse (at risk → degraded → down), so
the walk ends. Each affected object keeps the row that last set its state;
following those back gives the chain.

Hard rows with a `group` count together per source: the source goes down
when fewer than `group_min` of the group's targets still work, and is *at
risk* while any of them is lost. Each round collects the groups it touched
and loads all of their rows in one query.

`paths.analyse()` loads an object's whole dependency subgraph once, then
fails each object in it in memory (`paths.simulate`, same rules) to find
single points of failure. No queries per candidate.

## Signals

All receivers are connected from `ready()` with a `dispatch_uid` of the
form `netbox_relationships:<what>`. All have a sender except the rule check,
which listens to saves of every model and returns early for models that
never have links.

- **Deletes.** Any object can be a relationship end, so `pre_delete` is
  connected once per installed model, skipping Django internals, NetBox's
  change log and users, and this plugin's own tables (except
  `LogicalService`). The receiver first checks the index (one `exists()`
  query) and returns when nothing touches the object.
- **Relationships of a deleted object** are deleted with a Django
  `Collector` whose `origin` is the outer delete's origin, not with
  `rel.delete()`. Signals and the change log work as usual. netbox-change-
  approval gates a delete by its `origin`, so it treats these as part of
  the delete the user asked for (already let through, or refused as a
  whole) instead of as separate deletes that each need approval. Nothing
  is needed on change-approval's side for this.
- **After `migrate`** the index is rebuilt only when this plugin's
  migrations were in the plan or the index is empty. netbox-docker runs
  `migrate` on every start, so a plain restart skips the rebuild.
- **Rebuild now** enqueues `RebuildRelationshipIndexJob` instead of
  rebuilding in the request, and skips it when one is already pending or
  running.

## netbox-change-approval

With change-approval installed, a new relationship is saved at once and
its create request stays pending. Its index row exists like any other.
At query time, `integrations.pending_relationship_ids()` gives the ids of
relationships with a pending *create* request, as a subquery:

- impact analysis and path to the top exclude them (`Filters(exclude_pending=True)`);
- `graph.build()` marks their edges `pending: true`, drawn orange and dashed.

Nothing is stored, so approving or rejecting a request needs no index
update (a rejected create deletes the relationship, which drops its row).
Pending edits and deletes don't change the stored relationship until
approved, so they need nothing either.

## NetBox internals

These are not documented extension points. Check them on every new NetBox
minor release:

| Used | Where |
|---|---|
| `CablePath.path`, `is_complete`, and `_path` on interfaces and console ports | `topology.py`, `gaps.py` |
| `CableTermination._device_id` | `derived.py` |
| `Cluster._site`, `_region`, `_site_group`, `_location` | `scope.py` |
| `Prefix._depth` | `derived.py` |
| `registry['filtersets']` | `rules.py`, `forms/rules.py` |
| `ObjectType.objects.with_feature('bookmarks')` | `forms/common.py` |
| `netbox.context.current_request` | `access.py`, `rules.py` |
| `ObjectChange.postchange_data` of the current request | `rules.py` |
| `restrict_form_fields()`, `count_related()`, `get_field_value()` | `views/`, `forms/` |

## Tests

`python manage.py test netbox_relationships` from NetBox's `netbox/`
folder. The suite is small on purpose: validation, index updates,
impact propagation with redundancy, per-link impact, one derived provider,
uplinks through a patch panel to a virtual chassis, the uninstall
command, delete cleanup, rebuild after migrate, the Rebuild button,
pending relationships (change-approval stubbed out), a user with limited
permissions, the rule form with its change log, and settings.

`ruff check .` uses the settings in `pyproject.toml`.
