"""
Reads PLUGINS_CONFIG['netbox_relationships'], falling back to
default_settings, and warns about wrong values.

A wrong value never stops NetBox: get() uses the default instead, and
`manage.py check` (also run by migrate) prints a warning about it.
"""
from django.core.checks import Warning, register

from netbox.plugins.utils import get_plugin_config

from .constants import LAYERS

PLUGIN = 'netbox_relationships'


def _defaults():
    from . import NetBoxRelationshipsConfig
    return NetBoxRelationshipsConfig.default_settings


def _whole_number(minimum):
    def valid(value):
        # A number in quotes has always worked, so it still does.
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            return False
        return str(value).isdecimal() and int(value) >= minimum
    return valid


def _flag(value):
    return isinstance(value, bool)


def _tag(value):
    return value is None or isinstance(value, str)


def _tiers(value):
    return isinstance(value, (list, tuple)) and all(isinstance(tier, (list, tuple, str)) for tier in value)


def _type_list(value):
    return isinstance(value, (list, tuple)) and all(isinstance(label, str) for label in value)


def _switches(value):
    return isinstance(value, dict) and set(value) <= set(_defaults()['derived'])


def _layers(value):
    return isinstance(value, dict) and set(value.values()) <= {layer for layer, _title in LAYERS}


#: Setting -> (test of a usable value, what it must be).
RULES = {
    'default_depth': (_whole_number(1), 'a whole number, 1 or more'),
    'max_depth': (_whole_number(1), 'a whole number, 1 or more'),
    'max_nodes': (_whole_number(1), 'a whole number, 1 or more'),
    'refresh_delay': (_whole_number(0), 'a whole number of seconds'),
    'job_timeout': (_whole_number(1), 'a whole number of seconds'),
    'gateway_tag': (_tag, 'a tag slug'),
    'uplink_tag': (_tag, 'a tag slug'),
    'downlink_tag': (_tag, 'a tag slug'),
    'gateway_position': (lambda value: value in (None, 'first', 'last'), "None, 'first' or 'last'"),
    'hidden_nodes': (lambda value: value in ('placeholder', 'omit'), "'placeholder' or 'omit'"),
    'refresh_in_background': (_flag, 'True or False'),
    'tier_endpoints': (_flag, 'True or False'),
    'include_planned_in_impact': (_flag, 'True or False'),
    'network_tiers': (_tiers, 'a list with a list of device role slugs per tier'),
    'object_types': (_type_list, "a list of object types such as 'dcim.device'"),
    'derived': (_switches, 'a dict with link kinds from docs/configuration.md'),
    'layers': (_layers, 'a dict of object type to layer: ' + ', '.join(layer for layer, _title in LAYERS)),
}

#: Settings that are used as numbers.
NUMBERS = {'default_depth', 'max_depth', 'max_nodes', 'refresh_delay', 'job_timeout'}

#: Settings where None or an empty value has always meant "the default".
EMPTY_IS_DEFAULT = {'network_tiers', 'object_types', 'derived', 'layers', 'refresh_delay'}


def _usable(name, value):
    if not value and name in EMPTY_IS_DEFAULT:
        return True
    valid, _expected = RULES[name]
    return valid(value)


def get(name):
    """The value of a setting, or its default when the configured value can't be used."""
    value = get_plugin_config(PLUGIN, name)
    if name == 'derived' and isinstance(value, dict):
        return value  # an unknown kind is ignored; the others still count
    if not _usable(name, value):
        value = _defaults()[name]
    return int(value or 0) if name in NUMBERS else value


def derived_enabled(key):
    """True when the derived link kind `key` is switched on."""
    configured = get('derived') or {}
    return bool(configured.get(key, _defaults()['derived'].get(key, False)))


def depth(requested=None):
    """A traversal depth: the request's, else the default, never above max_depth."""
    try:
        value = int(requested) if requested not in (None, '') else get('default_depth')
    except (TypeError, ValueError):
        value = get('default_depth')
    return max(1, min(value, get('max_depth')))


@register()
def check_settings(app_configs, **kwargs):
    """Warns about wrong values. Runs with manage.py commands; no database queries."""
    return [
        Warning(f"{PLUGIN}: '{name}' must be {expected}. The default is used instead.", id=f'{PLUGIN}.W001')
        for name, (_valid, expected) in RULES.items() if not _usable(name, get_plugin_config(PLUGIN, name))
    ]
