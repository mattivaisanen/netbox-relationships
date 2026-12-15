# Rules

A rule links many objects at once: every object that matches a filter
needs (or is needed by) one or more targets. Rules stay live. When an
object starts or stops matching, its link appears or goes away.

Typical uses:

- every virtual machine tagged `badge-access` needs the access-control
  server,
- every device with the role `access-point` needs the wireless controller,
- every VM in one site needs that site's two DNS servers (as a redundancy
  group: losing one leaves the VMs at risk).

## Adding a rule

**Relationships → Rules → Add**:

1. **Object type**: the kind of objects the rule picks.
2. **Filter**: filter the NetBox list view of that type the way you want,
   then paste its address (or the part after `?`). Empty means every
   object of the type. The filter is checked when the rule is saved.
3. **Direction**: matching objects *need* the targets, or are *needed by*
   them.
4. **Relationship type**, **target type** and **targets**.
5. Optional: impact, label, a redundancy group (several targets that back
   each other up) and how many of them are needed.

The links a rule makes show with origin *Rule*. A manual relationship
between the same two objects wins over a rule link.

A disabled rule removes its links. Deleting a target removes it from the
rule; a rule left with no targets makes no links.
