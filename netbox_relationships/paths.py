"""
"Path to the top" for one object: the chains of things it needs, down to
objects that need nothing more (a core switch, a circuit, a power panel),
and which single objects it can't lose. Read only.

The object's dependency subgraph is loaded once (one query per hop). Then
each object in it is failed in turn, in memory, with the same rules as
impact analysis (redundancy groups included):

- a single point of failure takes the object down on its own;
- a "spare-less" object leaves it at risk: it keeps working, without its
  spare;
- shared cabling: a cable, port, patch panel or circuit that two
  "redundant" links both run through, so losing it takes the object down
  although each link's far end could be lost on its own.
"""
from collections import defaultdict

from . import settings
from .choices import ImpactChoices, ImpactStateChoices, StatusChoices
from .graph import DOWN, Filters, key, parse_key, resolve, shared_copy, walk
from .impact import _RANK, _group_state, _over

FAILED, AT_RISK = ImpactStateChoices.FAILED, ImpactStateChoices.AT_RISK

#: Most chains listed; the rest are counted.
MAX_PATHS = 25


def _end(row, side):
    return row[f'{side}_type_id'], row[f'{side}_id']


def simulate(rows, failed):
    """
    States of every node after `failed` fails, over the edge rows given
    (all directed, all carrying impact). `failed` may also be a hop of a
    link (a cable, port, panel or circuit): the links through it break.
    Pure: no queries.
    """
    failed_key = key(*failed)
    by_target = defaultdict(list)
    groups = defaultdict(list)
    cut = set()
    for row in rows:
        by_target[_end(row, 'target')].append(row)
        if row['group'] and row['impact'] == ImpactChoices.HARD:
            groups[(_end(row, 'source'), row['group'])].append(row)
        if failed_key in (row.get('hops') or ()):
            cut.add(row['pk'])
    state = {failed: FAILED}
    pending = [row for row in rows if row['pk'] in cut]
    frontier = {failed}
    while frontier or pending:
        changed = set()
        todo = pending + [row for target in frontier for row in by_target[target]]
        pending = []
        for row in todo:
            source = _end(row, 'source')
            if row['group'] and row['impact'] == ImpactChoices.HARD:
                new, _why = _group_state(groups[(source, row['group'])], state, cut)
            elif row['pk'] in cut:
                new = _over(row['impact'], FAILED)
            else:
                new = _over(row['impact'], state[_end(row, 'target')])
            if new is not None and _RANK[new] > _RANK[state.get(source)]:
                state[source] = new
                changed.add(source)
        frontier = changed
    return state


def _chains(start, rows):
    """Every chain from `start` to a node with no further needs (at most MAX_PATHS)."""
    out = defaultdict(list)
    for row in rows:
        target = _end(row, 'target')
        if target not in out[_end(row, 'source')]:  # parallel links make one chain, not two
            out[_end(row, 'source')].append(target)
    chains, more = [], 0
    stack = [(start, [start])]
    while stack:
        node, chain = stack.pop()
        nexts = [n for n in out[node] if n not in chain]
        if not nexts:
            if len(chain) > 1:
                if len(chains) < MAX_PATHS:
                    chains.append(chain)
                else:
                    more += 1
            continue
        for nxt in sorted(nexts, reverse=True):
            stack.append((nxt, chain + [nxt]))
    chains.sort(key=len)
    return chains, more


def analyse(user, node):
    """
    For one (ct, pk): {'chains': [[node dict, ...], ...], 'more': int,
    'single_points': [node dict], 'spares': [node dict], 'truncated': bool}.
    Empty chains when the object needs nothing.
    """
    filters = Filters(
        statuses=[StatusChoices.ACTIVE, StatusChoices.DECOMMISSIONING], impacting_only=True, exclude_pending=True,
        user=user,
    )
    hops, edges, truncated = walk({node}, DOWN, settings.get('max_depth'), filters,
                                  settings.get('max_nodes'))
    rows = [row for row in edges.values() if not row['symmetric']]
    if not rows:
        return {'chains': [], 'more': 0, 'single_points': [], 'spares': [], 'shared_cabling': [],
                'truncated': truncated}

    # Candidates: everything on the way, and the stack members whose uplinks
    # this one borrows (the first hop of a shared uplink copy, see derived.py).
    candidates = set(hops)
    for row in rows:
        if shared_copy(row):
            member = parse_key(row['hops'][0])
            if member is not None:
                candidates.add(member)
                hops.setdefault(member, 1)

    single, spares = [], []
    for candidate in candidates:
        if candidate == node:
            continue
        state = simulate(rows, candidate).get(node)
        if state == ImpactStateChoices.DOWN:
            single.append(candidate)
        elif state == AT_RISK:
            spares.append(candidate)

    # Cabling (cables, ports, panels, circuits) that every link of a
    # redundancy group runs through: the redundancy is only on paper.
    shared = set()
    groups = defaultdict(list)
    for row in rows:
        if row['group']:
            groups[(_end(row, 'source'), row['group'])].append(row)
    for group_rows in groups.values():
        if len(group_rows) < 2:
            continue
        common = set(group_rows[0].get('hops') or ())
        for row in group_rows[1:]:
            common &= set(row.get('hops') or ())
        shared |= {parse_key(hop) for hop in common} - {None}

    chains, more = _chains(node, rows)
    nodes = resolve(user, set(hops) | set(shared))

    def clean(n):
        return {k: v for k, v in nodes[n].items() if k != 'object'}

    def by_distance(items):
        return [clean(n) for n in sorted(items, key=lambda n: (hops[n], nodes[n]['label']))]

    return {
        'chains': [[clean(n) for n in chain[1:]] for chain in chains],
        'more': more,
        'single_points': by_distance(single),
        'spares': by_distance(spares),
        'shared_cabling': sorted((clean(n) for n in shared), key=lambda n: n['label']),
        'truncated': truncated,
    }
