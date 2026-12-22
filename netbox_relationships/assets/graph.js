/*
 * Dependency graph for netbox-relationships.
 *
 * Reads the graph API (nodes and edges around one object) and draws it with
 * Cytoscape.js. The toolbar reloads it with another depth, direction or
 * layout. Click a node to highlight everything it needs and everything that
 * needs it; double-click to open it. No other libraries, nothing loaded from
 * the internet.
 */
(function () {
  'use strict';

  // Border colour per node group: NetBox's own (Tabler) colour names, read
  // from the page's CSS so light and dark mode both match NetBox.
  var GROUPS = {
    business: 'purple', application: 'blue', external: 'gray', service: 'teal', vm: 'azure',
    cluster: 'indigo', chassis: 'cyan', device: 'secondary', circuit: 'orange', power: 'orange',
    other: 'gray', hidden: 'gray'
  };

  // Line colour of links worked out from NetBox data, by kind. Other kinds
  // are drawn in the muted colour.
  var LINKS = {service_parent: 'teal', power: 'orange', logical_parent: 'purple'};

  function cssVar(name) {
    return getComputedStyle(document.body).getPropertyValue('--tblr-' + name).trim();
  }

  /*
   * Line colour of one edge: the colour picked on the relationship type for
   * links added by hand or by a rule, NetBox's own colours for the rest.
   */
  function lineColor(e) {
    if ((e.origin === 'manual' || e.kind === 'rule') && e.color) { return '#' + e.color; }
    if (e.kind === 'cables' && e.impact === 'hard') { return cssVar('blue'); }  // an uplink
    return cssVar(LINKS[e.kind] || 'secondary');
  }

  function style() {
    var surface = cssVar('bg-surface');
    var text = cssVar('body-color');
    var muted = cssVar('secondary');
    var rules = [
      {
        selector: 'node',
        style: {
          'shape': 'round-rectangle', 'width': 170, 'height': 46, 'label': 'data(display)',
          'text-wrap': 'wrap', 'text-max-width': 156, 'text-valign': 'center', 'font-size': 12,
          'color': text, 'border-width': 1.5, 'background-color': surface, 'border-color': muted
        }
      },
      {selector: 'node[?root]', style: {'border-width': 3.5, 'border-color': cssVar('primary')}},
      {
        selector: 'edge',
        style: {
          'curve-style': 'bezier', 'width': 1.5, 'line-color': 'data(color)', 'target-arrow-color': 'data(color)',
          'target-arrow-shape': 'triangle', 'arrow-scale': 0.9, 'label': 'data(label)', 'font-size': 10,
          'color': muted, 'text-background-color': surface,
          'text-background-opacity': 0.9, 'text-background-padding': 2, 'text-rotation': 'autorotate'
        }
      },
      {
        // A virtual chassis drawn as a box around its members.
        selector: ':parent',
        style: {
          'shape': 'round-rectangle', 'text-valign': 'top', 'text-halign': 'center', 'text-margin-y': -4,
          'padding': 14, 'border-style': 'dashed', 'border-width': 1.5, 'font-weight': 600,
          'background-opacity': 0.35
        }
      },
      {selector: 'edge[?symmetric]', style: {'target-arrow-shape': 'none'}},
      {selector: 'edge[group != ""]', style: {'line-style': 'solid', 'width': 2.5, 'source-arrow-shape': 'none'}},
      {selector: 'edge[origin = "netbox"][group = ""]', style: {'line-style': 'dotted'}},
      {selector: 'edge[status = "planned"]', style: {'line-style': 'dashed', 'line-dash-pattern': [8, 5]}},
      {selector: 'edge[impact = "hard"][origin = "manual"]', style: {'width': 2.5}},
      // Waiting for approval in netbox-change-approval: drawn, but not counted in impact.
      {selector: 'edge[?pending]', style: {
        'line-style': 'dashed', 'line-dash-pattern': [4, 4], 'line-color': cssVar('orange'),
        'target-arrow-color': cssVar('orange')
      }},
      {selector: '.nbr-faded', style: {'opacity': 0.18}},
      {selector: 'node.nbr-picked', style: {'border-width': 4, 'border-color': cssVar('yellow')}}
    ];
    Object.keys(GROUPS).forEach(function (group) {
      rules.push({selector: 'node[group = "' + group + '"]', style: {'border-color': cssVar(GROUPS[group])}});
    });
    return rules;
  }

  /*
   * Positions for the layered layout, top to bottom: what needs something
   * sits above it. Members of a virtual chassis are drawn inside its box and
   * take part through the box.
   *
   * 1. Layers: each node goes one row below the lowest thing that needs it
   *    (longest path), so chains read straight down. Peer and other
   *    symmetric links don't set rows; peers end up side by side.
   * 2. Order within a row: a few sweeps that move each node towards the
   *    average position of its neighbours, which removes most crossings.
   * 3. Rows are centred; a box is as wide as its members.
   */
  var NODE_W = 190, ROW_H = 130, MEMBER_W = 180;

  function layered(data, parentOf) {
    var top = data.nodes.filter(function (n) { return !parentOf[n.id]; }).map(function (n) { return n.id; });
    var lift = function (id) { return parentOf[id] || id; };
    var down = {}, up = {}, peers = {};
    top.forEach(function (id) { down[id] = []; up[id] = []; peers[id] = []; });
    data.edges.forEach(function (e) {
      var a = lift(e.source), b = lift(e.target);
      if (a === b || !(a in down) || !(b in down)) { return; }
      if (e.symmetric) { peers[a].push(b); peers[b].push(a); return; }
      down[a].push(b);
      up[b].push(a);
    });

    // 1. Longest-path layers, guarded against loops.
    var level = {};
    top.forEach(function (id) { level[id] = 0; });
    for (var round = 0; round < top.length; round++) {
      var moved = false;
      top.forEach(function (id) {
        down[id].forEach(function (t) {
          if (level[t] < level[id] + 1 && level[id] + 1 < top.length) { level[t] = level[id] + 1; moved = true; }
        });
      });
      if (!moved) { break; }
    }
    // A node with only peer links joins its peer's row.
    top.forEach(function (id) {
      if (!down[id].length && !up[id].length && peers[id].length) { level[id] = level[peers[id][0]]; }
    });

    var rows = {};
    top.forEach(function (id) { (rows[level[id]] = rows[level[id]] || []).push(id); });
    var keys = Object.keys(rows).map(Number).sort(function (a, b) { return a - b; });
    var width = function (id) { return Math.max(1, (data.children[id] || []).length) * (data.children[id] ? MEMBER_W : NODE_W); };

    // 2. Barycenter sweeps, down then up.
    var order = {};
    var place = function () {
      keys.forEach(function (k) { rows[k].forEach(function (id, i) { order[id] = i; }); });
    };
    place();
    var mean = function (list) {
      var known = list.filter(function (id) { return id in order; });
      if (!known.length) { return null; }
      return known.reduce(function (sum, id) { return sum + order[id]; }, 0) / known.length;
    };
    for (var sweep = 0; sweep < 4; sweep++) {
      var seq = sweep % 2 ? keys.slice().reverse() : keys;
      seq.forEach(function (k) {
        var scored = rows[k].map(function (id) {
          var m = mean(sweep % 2 ? down[id].concat(peers[id]) : up[id].concat(peers[id]));
          return {id: id, score: m === null ? order[id] : m};
        });
        scored.sort(function (a, b) { return a.score - b.score; });
        rows[k] = scored.map(function (x) { return x.id; });
      });
      place();
    }

    // 3. Coordinates.
    var positions = {};
    keys.forEach(function (k, row) {
      var total = rows[k].reduce(function (sum, id) { return sum + width(id); }, 0);
      var x = -total / 2;
      rows[k].forEach(function (id) {
        var w = width(id);
        var cx = x + w / 2;
        var members = data.children[id];
        if (members) {
          members.forEach(function (m, i) {
            positions[m] = {x: cx + (i - (members.length - 1) / 2) * MEMBER_W, y: row * ROW_H};
          });
        } else {
          positions[id] = {x: cx, y: row * ROW_H};
        }
        x += w;
      });
    });
    return positions;
  }

  function layoutFor(name, data) {
    if (name === 'force') {
      return {name: 'cose', animate: false, nodeRepulsion: 9000, idealEdgeLength: 120, padding: 30};
    }
    if (name === 'concentric') {
      return {
        name: 'concentric', animate: false, padding: 30, minNodeSpacing: 30,
        concentric: function (node) { return 100 - node.data('hops'); }, levelWidth: function () { return 1; }
      };
    }
    // Layered: what an object needs sits below it, what needs it above.
    return {name: 'preset', positions: layered(data, data.parentOf), fit: true, padding: 30, animate: false};
  }

  /*
   * Cytoscape elements. A virtual chassis and its members become a box with
   * the members inside, instead of a node with "runs on" links to each.
   * Fills data.parentOf and data.children for the layout.
   */
  function elements(data) {
    var ids = {};
    data.nodes.forEach(function (n) { ids[n.id] = true; });
    data.parentOf = {};
    data.children = {};
    var edges = data.edges.filter(function (e) {
      if (e.kind === 'virtual_chassis' && ids[e.source] && ids[e.target] && !data.parentOf[e.target]) {
        data.parentOf[e.target] = e.source;
        (data.children[e.source] = data.children[e.source] || []).push(e.target);
        return false;
      }
      return true;
    });
    var nodes = data.nodes.map(function (n) {
      var display = n.label + (n.kind ? '\n' + n.kind : '');
      var extra = {display: display};
      if (data.parentOf[n.id]) { extra.parent = data.parentOf[n.id]; extra.display = n.label; }
      return {data: Object.assign({}, n, extra)};
    });
    edges = combine(edges, data.parentOf);
    edges = edges.map(function (e) {
      var label = e.label + (e.link_count > 1 ? ' \u00d7' + e.link_count : '') + (e.note && e.origin === 'manual' ? ': ' + e.note : '');
      return {data: Object.assign({}, e, {color: lineColor(e), label: label, group: e.group || ''})};
    });
    return nodes.concat(edges);
  }

  /*
   * Several links between the same two things drawn as one line with a
   * count: parallel cables between two devices, and every cable between two
   * stacks (a link to a stack member is drawn to the stack's box).
   */
  function combine(edges, parentOf) {
    var lift = function (id) { return parentOf[id] || id; };
    var merged = {};
    var out = [];
    edges.forEach(function (e) {
      if (e.origin === 'manual') { out.push(e); return; }
      var source = lift(e.source), target = lift(e.target);
      if (source === target) { return; }  // inside one stack
      var k = [source, target, e.label, e.kind, e.status, e.pending].join('|');
      if (merged[k]) {
        merged[k].link_count += e.link_count || 1;
        return;
      }
      merged[k] = Object.assign({}, e, {source: source, target: target, link_count: e.link_count || 1});
      if (source !== e.source || target !== e.target) { merged[k].note = ''; }
      out.push(merged[k]);
    });
    return out;
  }

  function download(name, type, content) {
    var link = document.createElement('a');
    link.href = typeof content === 'string' ? URL.createObjectURL(new Blob([content], {type: type})) : content;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function mermaid(data) {
    var ids = {};
    var lines = ['flowchart TD'];
    data.nodes.forEach(function (n, i) {
      ids[n.id] = 'n' + i;
      lines.push('  n' + i + '["' + String(n.label).replace(/"/g, "'") + '"]');
    });
    data.edges.forEach(function (e) {
      var arrow = e.symmetric ? ' --- ' : (e.origin === 'netbox' ? ' -.-> ' : ' --> ');
      lines.push('  ' + ids[e.source] + arrow.replace(/ $/, '') + '|' + e.label + '| ' + ids[e.target]);
    });
    return lines.join('\n') + '\n';
  }

  function hoverCard(container) {
    var card = document.createElement('div');
    card.className = 'nbr-hover';
    card.hidden = true;
    container.appendChild(card);
    return card;
  }

  function init(container) {
    var form = document.querySelector('[data-nbr-toolbar]');
    var status = document.getElementById('nbr-status');
    var card = hoverCard(container);
    var cy = null;
    var data = null;

    function params() {
      var q = new URLSearchParams();
      q.append('object', container.dataset.object);
      q.append('depth', form.elements.depth.value);
      q.append('direction', form.elements.direction.value);
      q.append('derived', form.elements.derived.checked ? 'true' : 'false');
      return q;
    }

    function draw() {
      if (cy) { cy.destroy(); }
      cy = cytoscape({
        container: container, elements: elements(data), style: style(),
        layout: layoutFor(form.elements.layout.value, data),
        wheelSensitivity: 0.25, minZoom: 0.15, maxZoom: 2.5
      });
      cy.on('tap', 'node', function (evt) {
        var node = evt.target;
        var chain = node.union(node.successors()).union(node.predecessors());
        cy.elements().addClass('nbr-faded').removeClass('nbr-picked');
        chain.removeClass('nbr-faded');
        node.addClass('nbr-picked');
      });
      cy.on('tap', function (evt) {
        if (evt.target === cy) { cy.elements().removeClass('nbr-faded nbr-picked'); }
      });
      cy.on('dbltap', 'node', function (evt) {
        var url = evt.target.data('url');
        if (url) { window.location.href = url; }
      });
      cy.on('mouseover', 'node', function (evt) {
        var n = evt.target.data();
        var pos = evt.target.renderedPosition();
        card.textContent = '';
        var title = document.createElement('strong');
        title.textContent = n.label;
        card.appendChild(title);
        [n.kind, n.status ? 'Status: ' + n.status : null, n.hops ? n.hops + (n.hops === 1 ? ' step away' : ' steps away') : 'This object']
          .filter(Boolean).forEach(function (line) {
            var div = document.createElement('div');
            div.textContent = line;
            card.appendChild(div);
          });
        card.style.left = (pos.x + 95) + 'px';
        card.style.top = Math.max(0, pos.y - 30) + 'px';
        card.hidden = false;
      });
      cy.on('mouseout', 'node', function () { card.hidden = true; });
    }

    function load() {
      status.textContent = '…';
      fetch(container.dataset.api + '?' + params().toString(), {
        credentials: 'same-origin', headers: {'Accept': 'application/json'}
      }).then(function (response) {
        if (!response.ok) { throw new Error(response.status + ' ' + response.statusText); }
        return response.json();
      }).then(function (json) {
        data = json;
        draw();
        var text = json.nodes.length + ' objects, ' + json.edges.length + ' links.';
        if (json.edges.length === 0) { text = container.dataset.empty; }
        if (json.truncated) { text += ' ' + container.dataset.truncated; }
        if (json.edges.some(function (e) { return e.pending; })) { text += ' ' + container.dataset.pending; }
        status.textContent = text;
      }).catch(function (error) {
        status.textContent = String(error);
      });
    }

    form.addEventListener('change', function (evt) {
      if (evt.target.name === 'layout' && data) { draw(); } else { load(); }
    });
    form.addEventListener('submit', function (evt) { evt.preventDefault(); });
    form.querySelectorAll('[data-nbr-action]').forEach(function (button) {
      button.addEventListener('click', function () {
        if (!cy || !data) { return; }
        var action = button.dataset.nbrAction;
        if (action === 'fit') { cy.fit(undefined, 30); }
        if (action === 'png') { download('dependency-graph.png', 'image/png', cy.png({full: true, scale: 2, bg: cssVar('bg-surface')})); }
        if (action === 'json') { download('dependency-graph.json', 'application/json', JSON.stringify(data, null, 2)); }
        if (action === 'mermaid') { download('dependency-graph.mmd', 'text/plain', mermaid(data)); }
      });
    });
    // Redraw in the new colours when NetBox's theme switches.
    new MutationObserver(function () { if (cy) { cy.style(style()); } })
      .observe(document.documentElement, {attributes: true, attributeFilter: ['data-bs-theme']});

    load();
  }

  document.addEventListener('DOMContentLoaded', function () {
    var container = document.getElementById('nbr-graph');
    if (container && window.cytoscape) { init(container); }
  });
})();
