# Configuration

Settings go in `PLUGINS_CONFIG` in NetBox's `configuration.py`. All are
optional.

```python
PLUGINS_CONFIG = {
    'netbox_relationships': {
        'default_depth': 3,
        'max_depth': 8,
    },
}
```

| Setting | Default | What it does |
|---|---|---|
| `default_depth` | `3` | Hops a graph shows when it opens. |
| `max_depth` | `8` | Most hops any graph, impact analysis or API call may walk. |
| `max_nodes` | `1000` | Objects collected before a result is cut short (and says so). |
| `gateway_tag` | `'gateway'` | IP address tag that marks a network's gateway. Links point toward it. See [network.md](network.md). |
| `gateway_position` | `None` | `'first'` or `'last'`: also treat that usable address of each prefix as its gateway, when it exists. |
| `refresh_in_background` | `True` | Work out network links in the background worker after a change. `False`: right after each save. |
| `refresh_delay` | `5` | Seconds to wait before a background refresh, so a burst of changes shares one run. |
| `job_timeout` | `1800` | Longest a rebuild or refresh may run in the background worker, in seconds. |
| `network_tiers` | `[]` | Optional override: device role slugs from the top of the network down, one list per tier. Not used while any tier exists under **Relationships → Network Tiers**. See [Network tiers](#network-tiers). |
| `tier_endpoints` | `True` | With tiers set, devices whose role is in no tier sit below the last tier. |
| `uplink_tag` | `'uplink'` | Interface tag that means "this device needs the far end of this cable". |
| `downlink_tag` | `'downlink'` | Interface tag that means "the far end needs this device". |
| `derived` | see below | Which links are read from NetBox's own data. |
| `object_types` | `[]` | Object types (`'dcim.device'`, ...) that get the card and tabs. Empty means the common ones. |
| `hidden_nodes` | `'placeholder'` | Objects a user may not view: `'placeholder'` shows "Hidden object", `'omit'` leaves them out. |
| `include_planned_in_impact` | `False` | Count *planned* relationships in impact analysis by default. |
| `layers` | `{}` | Service map layer per object type, for example `{'dcim.device': 'network'}`. Layers: `business`, `workload`, `compute`, `network`, `facility`. |

Restart NetBox and its worker after a change. For a value that can't be used,
`python manage.py check` prints a warning and the default is used.

## Derived links

Each kind can be switched on or off. Give only the ones to change:

```python
'derived': {'cables': False, 'placement': True},
```

| Key | Default | Link |
|---|---|---|
| `vm_cluster` | on | VM runs on its cluster, and on its device if pinned (hard). |
| `cluster_hosts` | on | Cluster runs on its devices (hard, as one redundancy group: one host failing leaves it at risk, all failing take it down). |
| `service_parent` | on | NetBox service runs on its device or VM (hard). |
| `cables` | on | Network cables, followed through patch panels: *uplinks to* toward the gateway, *is a peer of* at the same level, *connects to* (no impact) where no gateway is known. See [network.md](network.md). |
| `management` | off | Management-only interfaces and console cables: *is managed via* (no impact). |
| `device_bays` | on | Device in another device's bay is installed in it (hard). |
| `power` | on | Device powered by its PDU or power feed (hard, all power supplies as one redundancy group); power feed fed by its panel (hard). |
| `circuits` | on | Circuit terminates at a site or provider network. |
| `virtual_chassis` | on | Virtual chassis runs on its members (hard, as one redundancy group). |
| `logical_parent` | on | Logical service consists of its child services. |
| `placement` | off | Device sits in its rack, location or site. |
| `ip_prefix` | off | IP address in its prefix, prefix in its VLAN. |

After a change, run:

```bash
python manage.py rebuild_relationship_index
```

The same rebuild runs as a NetBox system job every night.

## Network tiers

Tiers are optional. Without them, links point toward each network's
gateway (see [network.md](network.md)). Add tiers only where that gets the
direction wrong.

Add them under **Relationships → Network Tiers** (level 1 at the top), or
in `configuration.py`:

```python
'network_tiers': [
    ['border-router'],
    ['spine'],
    ['leaf', 'leaf-storage'],
],
```

Between two devices that both have a tier, the lower tier uplinks to the
higher one, and devices in the same tier are peers. Tiers changed in the
UI apply straight away; after changing the setting, run
`rebuild_relationship_index`.
