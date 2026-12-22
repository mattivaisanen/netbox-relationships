# Network links

The plugin works out how the network hangs together from data NetBox
already has: cables, interfaces, IP addresses and prefixes. Nothing has to
be typed in by hand, but one thing has to be marked: the gateways.

## How direction is found

A cable only says that two ports are connected. To know which end needs
the other, the plugin looks for the **gateway** of each network and points
every link toward it.

1. For each prefix, find its gateway address:
   - an IP address tagged `gateway` (the `gateway_tag` setting),
   - else an address with an FHRP or VIP role (VIP, VRRP, HSRP, GLBP, CARP),
     or one assigned to an FHRP group,
   - else, only if `gateway_position` is set, the first or last usable
     address of the prefix, when it exists in NetBox.
2. The device holding that address (or the devices in its FHRP group) is
   the top of that part of the network. For an address on a virtual
   machine, it is the VM's device, or the devices of its cluster.
3. Every cabled device is measured by how many links it is from the
   nearest gateway. A link between two devices points from the farther one
   to the nearer one: the farther device **uplinks to** the nearer one.
   Two devices at the same distance are **peers**.

Traffic between different prefixes goes through the device that holds the
gateway, so a gateway in another prefix needs no extra links.

Where there is no gateway at all, links stay **connects to**: no
direction, no impact. The **Missing Information** page lists those places.

## Overriding the direction

- **Interface tags** win over everything: `uplink` on the interface of the
  device that needs the far end, `downlink` on the other side.
- **Network tiers** (optional): order device roles from the top of the
  network down under **Relationships → Network Tiers**, or with the
  `network_tiers` setting. Between two devices that both have a tier, the
  tiers decide instead of the distance. Use them only where the gateway
  rule gets something wrong.
- Circuits sit above every device: the device at a circuit's end needs it.

## What a link runs through

Each link follows the full cable path, so it remembers every cable, front
port, rear port, patch panel and circuit on the way (its **hops**). Two
links that share a trunk cable between patch panels both go down when that
trunk is cut, and impact analysis shows it. A link counts as planned while
any cable on its path is planned.

Cables, ports and patch panels get their own **Relationships** tab,
listing the links that run through them.

## Redundancy

All uplinks of one device back each other up: losing one leaves the device
**at risk**, losing all takes it **down**. When every redundant link runs
through the same trunk or panel, the Relationships tab warns that the
redundancy shares cabling.

In a virtual chassis (a stack, or two switches acting as one) every link
stays on the member it is cabled to, so each member's page and impact show
what hangs on that member. For direction the members count as one switch,
and cables between members make no link. The members share their uplinks:
a member whose own uplink is cut still gets out through another member,
so losing one member leaves the others at risk, not down. Something
cabled to two members is at risk when one fails and down when both do.

## Skipped and optional

- Disabled interfaces and incomplete cable paths make no link. The **Missing Information**
  page lists paths that stop early.
- Management-only interfaces make no uplink. With the `management` derived
  kind switched on, they and console cables make an **is managed via** link
  with no impact.
- A device in another device's bay **is installed in** it (hard).

## When links are updated

Saving a cable, interface, IP address, tag or tier queues one refresh in
NetBox's background worker, a few seconds later (`refresh_delay`). Changes
made in the meantime join the same refresh, so replacing a whole switch
costs one or two refreshes, not one per port. Only links that changed are
written. While a refresh is waiting or running, Relationships tabs say so.

The background worker (`netbox-rq`) must be running. Without it, set
`refresh_in_background: False` to refresh straight after each save.
