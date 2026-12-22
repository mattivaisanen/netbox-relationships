# Installation

## Install

1. Install the package into NetBox's virtual environment:

   ```bash
   source /opt/netbox/venv/bin/activate
   pip install git+https://github.com/mattivaisanen/netbox-relationships.git@v0.4.0
   ```

   To keep it across NetBox upgrades, add the same line to
   `/opt/netbox/local_requirements.txt`.

2. Enable it in `configuration.py`, with any settings from
   [configuration.md](configuration.md):

   ```python
   PLUGINS = ['netbox_relationships']
   ```

3. Create the tables and the default relationship types. This also reads
   the links NetBox already holds:

   ```bash
   cd /opt/netbox/netbox
   python manage.py migrate netbox_relationships
   ```

4. Restart NetBox and its worker:

   ```bash
   sudo systemctl restart netbox netbox-rq
   ```

## Permissions

| To do this | A user needs |
|---|---|
| See the card, tabs, graph, impact analysis, all links and gaps | `view_relationship` |
| See the service map | `view_logicalservice` |
| Add, change or delete relationships | `add_`, `change_`, `delete_relationship` |
| Manage relationship types | `*_relationshiptype` |
| Manage logical services | `*_logicalservice` |
| Manage rules | `*_relationshiprule` |
| Manage network tiers | `*_networktier` |
| Start a rebuild of the links | `change_relationship` |

Permissions with constraints work everywhere. Relationships a user may not
view are left out of lists, graphs and impact analysis, which then says that
the result may be incomplete. Objects a user may not view show as "Hidden
object". Links read from NetBox need only `view_relationship`.

## Upgrading

```bash
pip install --upgrade --force-reinstall --no-deps git+https://github.com/mattivaisanen/netbox-relationships.git@v0.4.0
cd /opt/netbox/netbox && python manage.py migrate
sudo systemctl restart netbox netbox-rq
```

## Uninstalling

If the plugin is simply taken out of `PLUGINS`, NetBox keeps working: its
own tables are untouched. Some rows NetBox keeps about the plugin's objects
(change log entries, bookmarks, tag assignments) would then point at nothing
and can break the pages that list them. Remove it in this order instead:

1. `python manage.py prepare_relationships_uninstall` removes those rows.
   Add `--dry-run` to only list them.
2. `python manage.py migrate netbox_relationships zero` drops the plugin's
   tables.
3. Take `netbox_relationships` out of `PLUGINS` and restart NetBox.
4. `pip uninstall netbox-relationships`.
