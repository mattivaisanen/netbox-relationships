# Changelog

## 0.4.0 (2026-12-22)

New:

- `job_timeout` setting for background rebuilds (30 minutes; it was
  NetBox's 5).
- `manage.py check` warns about wrong settings, and the default is used.
- The change log of a rule shows its targets and scope.

Changed:

- The impact page needs *view relationship*, the service map needs *view
  logical service*, and the tabs need *view relationship*. Users without
  them lose access to these pages.
- Relationships a user may not view are left out of graphs, All Links, tabs
  and impact analysis, which says when a result may be incomplete.
- Names of objects a user may not view show as "Hidden object" in
  relationship and rule lists, on their pages and in the REST API
  (`source` and `target` are then `null`).
- Adding several relationships at once, and adding the common types, follow
  permissions with constraints.
- Import accepts the same object types as the form, and only objects the
  user may view.
- Needs Python 3.12, as NetBox 4.7 does.
- All Links has one filter bar with Filter and Clear buttons. Saved
  addresses keep working.
- Impact shows as Hard, Soft or None. The forms explain what they mean.
  The impact `label` in the REST API and the text in table exports change
  the same way; the stored values (`hard`, `soft`, `none`) do not.
- The menu item Rules is now Relationship Rules, and headings and buttons
  use the same capitals as NetBox.
- The dependency graph uses NetBox's colors for links worked out from
  NetBox data. Colors picked on a relationship type stay as they are.
- An empty list of relationships says what a relationship is for.
- All texts are reviewed and use clear, standard English. *Gaps* is now
  *Missing Information*, *Kind* is *Type*, and *Needs* and *Needed by* are
  *Requires* and *Required by*. Stored values, settings and API fields keep
  their names; column headings in exports and label texts in the API follow
  the new texts.

Fixed:

- Editing a rule no longer removes targets of other types.
- Changing a relationship type updates the links made by rules at once.
- The relationship types list shows how many relationships each type has.
- A device role can no longer be put in two network tiers through the REST
  API or import. Tiers that already share a role keep working until edited.
- Addresses with an unknown object type or service no longer give a server
  error.
- The rules list no longer has an Import button, and the network tiers list
  no Edit Selected button: both led to a missing page.
- The note above the network tiers list reads as one text.
- The Gaps page and the rebuild of IP address links are faster on large
  networks.

## 0.3.3 (2026-12-21)

Security fix, upgrading is recommended:

- The rule form's Result preview only lists object types a rule can pick,
  and only objects the user may view.

## 0.3.2 (2026-12-16)

Fixed:

- A stack member with no uplink of its own now depends on the other
  members' uplinks: losing the member that holds them takes it, and what
  hangs on it, down. Path to the top lists that member as a single point
  of failure.
- Failing a virtual chassis in impact analysis fails all its members.
- Upgrading next to other plugins: their migrations can save or delete
  objects before this plugin's tables exist. Those saves are skipped and
  the index is rebuilt after `migrate`, and deletes no longer fail.
- Network refresh and rebuild jobs lost by the worker (or a Redis
  restart) no longer block new ones.
- Rules saved outside a request (shell, scripts) get their links at once.
- REST API: creating or updating a rule with targets or scope works.
  Scope rows of a kind the rule's object type can't use are refused, and
  such a row matches nothing instead of every object.
- The Relationships card and Impact button can no longer break another
  plugin's page, and find tabs on plugin models.
- `prepare_relationships_uninstall` also removes this plugin's queued jobs.
- Impact page and API: small input handling fixes.

## 0.3.1 (2026-12-15)

New:

- Rule scope: pick a rule's objects with rows of include or exclude, a
  kind (site, region, cluster, role, tag, tenant, ...) and objects, with a
  live Result preview. The filter stays as an optional extra condition.
- A card with many links on the Relationships tab lists them by kind with
  a count. The object page card shows counts only.
- The dependency graph draws parallel links between the same two devices,
  and all links between two stacks, as one line with a count.

Changed:

- Links of a stack or switch pair stay on the member switch they are
  cabled to, instead of on the virtual chassis. Members share their
  uplinks, so losing one member leaves the others at risk.

Fixed:

- Upgrading no longer rolls back a migration on PostgreSQL (rule checks ran
  on Django's own migration records).
- All links failed where another plugin has a model with a reverse
  `device` relation.
- VM names in graphs no longer start with their host's name.
- The "updating relationships" notice no longer stays when no background
  worker runs.

Upgrading: run `migrate`.

## 0.3.0 (2026-12-15)

New:

- Network links point toward each network's gateway: an IP address tagged
  `gateway`, or one with an FHRP or VIP role. Network tiers are no longer
  needed; they stay as an optional override.
- Each network link follows its full cable path. Cutting a trunk, a patch
  cable or a patch panel now shows everything behind it in impact
  analysis, and redundancy that runs through the same cabling is flagged.
- Cables, ports and patch panels get a Relationships tab listing the links
  through them.
- Rules: link every object matching a filter to one or more targets. Rule
  links stay current as objects change.
- Gaps page: incomplete cable paths, prefixes without a gateway, devices
  without a direction.
- Optional *is managed via* links for management ports and console
  cables (`management`, off by default), and *is installed in* for devices
  in device bays.
- `netbox_relationships.public` for other plugins: `downstream_of()`,
  `links_of()`, `single_points_of()`.

Changed:

- Network links are worked out in the background worker a few seconds
  after a change, so a burst of changes shares one run. The Relationships
  tab shows a notice while an update is waiting.
- Pages use NetBox's own card, table and colour styles.

Upgrading: run `migrate`. Tag your gateway addresses `gateway` (or keep
your tiers). Existing relationship types are not changed.

## 0.2.1 (2026-11-21)

New:

- With netbox-change-approval installed, relationships waiting for
  approval show in graphs as orange dashed lines and no longer count in
  impact analysis or path to the top.

Fixed:

- Deleting an object with relationships no longer needs a separate
  approval for each relationship in netbox-change-approval: they are
  part of the one delete.
- Restarting NetBox (which runs `migrate`) no longer rebuilds the whole
  link index every time; it rebuilds only when the plugin's migrations
  ran or the index is empty.
- **Rebuild now** runs in the background worker, so it can't time out on
  a large NetBox.
- Deleting objects that can never have relationships (change log entries,
  users, sessions) no longer runs the plugin's check.

## 0.2.0 (2026-11-09)

New:

- Network tiers: order device roles from the top of the network down
  (**Relationships → Network Tiers**, or the `network_tiers` setting), and
  network cables become "uplinks to" the device in the tier above, with
  impact. Cables are followed through patch panels.
  Devices in the same tier are peers. Interface tags `uplink` and
  `downlink` set the direction by hand. Management-only interfaces are
  ignored.
- Virtual chassis members count as their chassis: the chassis has the
  uplinks and runs on its members. Several cables between the same two
  ends show as one link with a count.
- Redundancy groups and the new impact state *at risk*: a switch's
  uplinks, a cluster's hosts, a chassis' members and a device's power
  supplies back each other up. Losing one leaves what depends on them at
  risk; losing all takes it down. Relationships can be put in a group too.
- Each relationship can set its own impact and a label; the type only
  gives the default.
- Add what an object needs, or what needs it, many objects at a time, from
  the Relationships card or tab. The form asks what happens when the
  needed object fails.
- Path to the top on the Relationships tab: every chain of things an
  object stands on, its single points of failure and what is redundant.
- All links: every link, manual and from NetBox, with its origin and a
  Rebuild now button.
- "Add common types" on the relationship types list.
- The layered graph places what needs something above it, draws a virtual
  chassis as a box around its members, and shows devices by role.

Changed:

- New installs get four relationship types (Depends on, Runs on,
  Connects to, Related to). Existing installs keep all of theirs.
- The Relationships card and tab list links by meaning (needs, needed by,
  other) with their origin, instead of manual and derived apart.
- A cluster now *runs on* its hosts as a hard redundancy group instead of
  a soft link to each.
- A virtual chassis *runs on* its members instead of each member being
  "a member of" it with no impact.
- `manage.py migrate` rebuilds the link index, so links from NetBox show
  straight after an install or upgrade.

Fixed:

- Impact analysis said nothing when a switch failed; it now explains when
  an object has no links that carry impact.

## 0.1.0

First release.

- Relationship types with forward and reverse labels, impact (hard, soft,
  none), symmetric types, allowed object types, cardinality and loop checks.
  Eleven common types are created on install.
- Relationships between any two NetBox objects, with status and criticality.
- Logical services: business services, applications, components and
  external services, with owner, tenant and contacts.
- Links read from NetBox: VM to cluster, cluster to hosts, service to its
  device or VM, cables, power, circuits, virtual chassis and logical service
  parents. Rack placement and IP/prefix links are available but off.
- An edge index kept current by signals, a nightly rebuild job and the
  `rebuild_relationship_index` command.
- Relationships card, Relationships tab, Dependency graph tab and Impact
  button on object pages.
- Dependency graph with depth, direction and layout controls, and export to
  PNG, JSON and Mermaid.
- Impact analysis page with a "why" chain per affected object, and a
  service map per business service.
- REST API for all models, plus `graph/` and `impact/` endpoints.
- `prepare_relationships_uninstall` command.
