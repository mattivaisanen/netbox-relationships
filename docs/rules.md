# Rules

A rule links many objects at once: every object that matches a filter
needs (or is needed by) one or more targets. Rules stay live. When an
object starts or stops matching, its link appears or goes away.

Typical uses:

- every virtual machine tagged `needs-dns` needs the DNS server,
- every device with the role `access-point` needs the wireless controller,
- every VM in one site needs that site's two DNS servers (as a redundancy
  group: losing one leaves the VMs at risk).

## Adding a rule

**Relationships → Relationship Rules → Add**:

1. **Object type**: the kind of objects the rule picks.
2. **Scope**: rows of *include or exclude*, a kind, and objects. For
   devices and VMs the kinds are where or what they are: site, region,
   site group, location, rack, cluster, cluster group or type, role,
   platform, device type, manufacturer, tenant, tenant group, tag, VLAN.
   Any object type can also pick objects one by one.
3. **Scope by filter** (optional): filter the NetBox list view of that type,
   then paste its address (or the part after `?`). It is one more
   condition on top of the rows.
4. **Direction**: matching objects *need* the targets, or are *needed by*
   them.
5. **Relationship type**, **target type** and **targets**.
6. Optional: impact, label, a redundancy group (several targets that back
   each other up) and how many of them are needed.

The **Result** card under the scope shows what the rule picks while you
edit it.

The form edits targets of one type. Targets of other types, added through
the REST API, are kept, and so are targets and scope objects you may not
view; the form says how many.

The rule's change log shows its targets and scope with every change.

## How scope rows combine

- Several objects in one row: any of them (site A *or* site B).
- Rows of different kinds: all of them (site A *and* role "web").
- Objects picked one by one are always in, whatever the other rows say.
- Exclude rows always win, also over objects picked one by one.
- No rows and no filter: every object of the type.
- A VM is at a site, region or location when it says so itself or when its
  cluster is scoped there.

The links a rule makes show with origin *Rule*. A manual relationship
between the same two objects wins over a rule link.

A disabled rule removes its links. Deleting a target removes it from the
rule. Deleting an object used in the scope makes the rule pick less, never
more: a site row whose site is gone matches nothing.

A rule is checked again when one of its objects is saved. Changes to the
scope objects themselves (a cluster moved to another site) are picked up
by the nightly rebuild, or right away with **All Links → Rebuild Now**.
