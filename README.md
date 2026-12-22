# netbox-relationships

A NetBox plugin that records **what depends on what**. NetBox already knows
where things are and how they are cabled. This plugin adds the part it is
missing: which application runs on which virtual machine, which database a
service needs, which power feed keeps a rack alive, and which business
service falls over when any of those fail.

Use it to answer two questions:

- **"If this breaks, what stops working?"** Pick one or more objects and see
  everything that goes down or runs degraded because of them, with the chain
  of links that explains why.
- **"How is this put together?"** Open any object and see what it needs and
  what needs it, as a list or as an interactive graph.

![Impact analysis: what stops working when a host and a database fail](docs/images/impact.png)

## What it does

- **Relationships** between any two NetBox objects: *depends on*, *runs
  on*, *backed up by* and more. Each type says how far a failure spreads.
- **Links read from NetBox itself**: virtual machines on clusters, services
  on devices, cables, power feeds, circuits and virtual chassis. They
  follow NetBox's data by themselves.
- **Network direction**: tag each network's gateway address, and cables
  become *uplinks to*, followed through patch panels.
- **Rules**: link every object that matches a filter to the same targets.
- **Redundancy**: links can back each other up, so losing one leaves an
  object at risk and losing all takes it down.
- **Logical services** for business services and applications that NetBox
  has no object for.
- **Impact analysis**, a **service map** and a **dependency graph**.
- **On object pages**: a Relationships card and tab, a graph and an Impact
  button.
- **Missing Information**: a list of what keeps links from being worked out.
- **REST API** for everything, graph and impact results included.

Everything follows NetBox's permissions: relationships a user may not view
are left out, and objects they may not view appear as "Hidden object".

With netbox-change-approval installed, relationships waiting for approval
are drawn as pending and don't count in impact analysis.

## Requirements

- NetBox 4.7 or later (tested on 4.7.0 and 4.7.7). On an older NetBox the
  plugin is skipped with a warning and NetBox starts without it.
- NetBox's background worker (`netbox-rq`) running, for link updates.
- No other plugins or Python packages. The graph library (Cytoscape.js) is
  bundled; nothing is loaded from the internet.

## Installation

```bash
pip install git+https://github.com/mattivaisanen/netbox-relationships.git@v0.4.0
```

```python
# configuration.py
PLUGINS = ['netbox_relationships']
```

```bash
cd /opt/netbox/netbox && python manage.py migrate netbox_relationships
sudo systemctl restart netbox netbox-rq
```

Give users the `netbox_relationships` permissions they need under
**Admin → Permissions**. See [docs/installation.md](docs/installation.md).

## Upgrading

```bash
pip install --upgrade --force-reinstall --no-deps git+https://github.com/mattivaisanen/netbox-relationships.git@v0.4.0
cd /opt/netbox/netbox && python manage.py migrate
```

Use the version you want in place of `v0.4.0`, then restart NetBox and its
worker. When the upgrade brings a migration, `migrate` also
rebuilds the plugin's link index. The
[changelog](CHANGELOG.md) lists what each version needs.

## Uninstalling

The plugin never changes NetBox's own tables, so NetBox keeps working if it
is removed. To remove it cleanly:

```bash
cd /opt/netbox/netbox
python manage.py prepare_relationships_uninstall
python manage.py migrate netbox_relationships zero
```

Then take `netbox_relationships` out of `PLUGINS`, restart NetBox and
`pip uninstall netbox-relationships`.

## Documentation

- [Installation, upgrading and uninstalling](docs/installation.md)
- [Using the plugin](docs/usage.md)
- [Network links](docs/network.md)
- [Rules](docs/rules.md)
- [Configuration](docs/configuration.md)
- [REST API](docs/api.md)
- [Developer notes](DEVELOPER.md)
- [Changelog](CHANGELOG.md)

## License

Apache License 2.0, see [LICENSE](LICENSE). Includes
[Cytoscape.js](https://js.cytoscape.org) 3.30.2 (MIT, see
`netbox_relationships/assets/LICENSE-cytoscape.txt`).
