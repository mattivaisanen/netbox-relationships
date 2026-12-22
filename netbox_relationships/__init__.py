"""
NetBox plugin for relationships and dependencies between any NetBox objects:
what an object needs, what needs it, and what stops working when it fails.
See README.md and docs/.
"""
from netbox.plugins import PluginConfig


class NetBoxRelationshipsConfig(PluginConfig):
    name = 'netbox_relationships'
    verbose_name = 'Relationships'
    description = (
        'Document how NetBox objects depend on each other. Uses manual relationships and links from existing '
        'NetBox data. Includes a dependency graph, impact analysis and a service map.'
    )
    version = '0.4.0'
    author = 'Matti'
    base_url = 'relationships'
    # The oldest NetBox release the tests run on.
    min_version = '4.7.0'

    # See docs/configuration.md.
    default_settings = {
        # How many hops a graph shows when it opens, and the most any
        # graph, impact analysis or API call may walk.
        'default_depth': 3,
        'max_depth': 8,
        # Stop collecting objects after this many, so one request can't
        # load the whole database. The result then says it was cut short.
        'max_nodes': 1000,
        # Network links point toward the gateway: the device holding an IP
        # address with this tag (or an FHRP / VIP role) is the top of its
        # part of the network. See docs/network.md.
        'gateway_tag': 'gateway',
        # Also treat the 'first' or 'last' usable address of each prefix
        # as its gateway, when it exists in NetBox. None: off.
        'gateway_position': None,
        # Optional override: device role slugs from the top of the network
        # down, one list per tier: [['spine'], ['leaf']]. Between two
        # devices in tiers, the tiers decide the direction instead of the
        # distance from a gateway.
        'network_tiers': [],
        # Work out network links in NetBox's background worker after a
        # change, refresh_delay seconds later, so a burst of edits shares
        # one run. False: work them out right after each save instead.
        'refresh_in_background': True,
        'refresh_delay': 5,
        # Longest a rebuild or refresh may run in the background worker, in
        # seconds. NetBox's own limit (5 minutes) is short for a large network.
        'job_timeout': 1800,
        # With tiers set, devices whose role is in no tier (servers,
        # firewalls, access points) sit below the last tier.
        'tier_endpoints': True,
        # Interface tags that set the direction by hand: "uplink" on an
        # interface means its device needs the far end, "downlink" the reverse.
        'uplink_tag': 'uplink',
        'downlink_tag': 'downlink',
        # Links worked out from NetBox's own data, by kind. Each one can be
        # switched off; run `manage.py rebuild_relationship_index` after a
        # change. See derived.py for what each kind adds.
        'derived': {
            'vm_cluster': True,       # VM runs on its cluster (and its device, if pinned)
            'cluster_hosts': True,    # cluster runs on its devices (needs at least one)
            'service_parent': True,   # service runs on its device or VM
            'cables': True,           # network cables: uplinks, peers or plain connections (see docs/network.md)
            'management': False,      # management ports and console cables: "is managed via", no impact
            'device_bays': True,      # device in another device's bay runs on that device
            'power': True,            # device powered by power feed / PDU; feed fed by panel
            'circuits': True,         # circuit terminates at site or provider network
            'virtual_chassis': True,  # virtual chassis runs on its members (needs at least one)
            'logical_parent': True,   # business service consists of its applications
            'placement': False,       # device sits in its rack, location or site
            'ip_prefix': False,       # IP address in prefix, prefix in VLAN
        },
        # Object types ('dcim.device', ...) whose pages get the
        # Relationships card and tabs. Empty: the common ones in
        # constants.TAB_MODELS.
        'object_types': [],
        # Objects a user may not view, in graphs and impact results:
        # 'placeholder' shows a grey "Hidden object", 'omit' leaves them out.
        'hidden_nodes': 'placeholder',
        # Count links with status "planned" in impact analysis by default.
        'include_planned_in_impact': False,
        # Service map layer per object type, over the defaults in
        # constants.DEFAULT_LAYERS: {'dcim.device': 'network', ...}.
        'layers': {},
    }

    menu = 'navigation.menu'
    template_extensions = 'template_content.template_extensions'

    def ready(self):
        super().ready()

        from . import jobs, settings, signals, tabs  # noqa: F401 (registers jobs, checks, receivers and tabs)
        signals.connect()
        signals.connect_post_migrate(self)
        tabs.register()


config = NetBoxRelationshipsConfig
