/*
 * Delegated event dispatcher that replaces the inline on* attributes, so the
 * dashboard can run under a CSP with script-src 'self'.
 *
 * Markup contract. For an event type T (click, change, input, keydown, ...):
 *   data-on-T="fnName"            global function or dotted path (SvcsSimple.toggle)
 *   data-on-T="fnA fnB"           several no-argument calls, in order
 *   data-args-T='["a", 2]'        JSON array of arguments for a single fnName
 *   data-prevent-T                call preventDefault() first
 *   data-stop-T                   stop the event from reaching ancestors' handlers
 *
 * Argument tokens: "$this" is the element, "$event" the event, "$value" and
 * "$checked" read from the element, "$window.a.b" reads window.a.b when the
 * handler runs. Names starting with "@" are built-ins listed in BUILTINS.
 *
 * svcsOn() builds these attributes for markup that scripts generate.
 */
(function () {
  'use strict';

  var BUBBLING = ['click', 'change', 'input', 'keydown', 'mouseover', 'mouseout', 'mousemove', 'submit'];
  // These do not bubble, so they are caught in the capture phase and only the
  // element that received the event is considered.
  var DIRECT = ['toggle', 'focus', 'blur', 'mouseenter', 'mouseleave'];

  function attrEsc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function svcsOn(type, fn, args, opts) {
    var out = ' data-on-' + type + '="' + attrEsc(fn) + '"';
    if (args && args.length) out += ' data-args-' + type + '="' + attrEsc(JSON.stringify(args)) + '"';
    if (opts && opts.prevent) out += ' data-prevent-' + type;
    if (opts && opts.stop) out += ' data-stop-' + type;
    return out;
  }

  function resolve(path) {
    var parts = path.split('.');
    var owner = null;
    var cur = window;
    for (var i = 0; i < parts.length; i++) {
      if (cur == null) return null;
      owner = cur;
      cur = cur[parts[i]];
    }
    return typeof cur === 'function' ? { fn: cur, owner: owner } : null;
  }

  function wrapEvent(ev, el) {
    return new Proxy(ev, {
      get: function (target, key) {
        if (key === 'currentTarget') return el;
        var v = target[key];
        return typeof v === 'function' ? v.bind(target) : v;
      },
    });
  }

  function token(arg, el, ev) {
    if (typeof arg !== 'string' || arg.charAt(0) !== '$') return arg;
    if (arg === '$this') return el;
    if (arg === '$event') return wrapEvent(ev, el);
    if (arg === '$value') return el.value;
    if (arg === '$checked') return el.checked;
    if (arg.indexOf('$window.') === 0) {
      return arg.slice(8).split('.').reduce(function (o, k) { return o == null ? o : o[k]; }, window);
    }
    return arg;
  }

  function call(path, args) {
    var target = resolve(path);
    if (!target) {
      console.error('inline_events: no function named ' + path);
      return;
    }
    return target.fn.apply(target.owner, args);
  }

  var BUILTINS = {
    '@style': function (el, ev, args) {
      Object.keys(args[0]).forEach(function (k) { el.style[k] = args[0][k]; });
    },
    '@enter': function (el, ev, args) {
      if (ev.key === 'Enter') call(args[0], []);
    },
    '@ifopen': function (el, ev, args) {
      if (!el.open) return;
      args.forEach(function (name) { if (resolve(name)) call(name, []); });
    },
    '@eventsToggle': function (el) {
      if (el.open) {
        call('eventsRefresh', []);
        call('eventsAutoStart', []);
      } else {
        call('eventsAutoStop', []);
      }
    },
    '@mirror': function (el, ev, args) {
      var out = document.getElementById(args[0]);
      if (out) out.textContent = args.length > 1 ? (+el.value).toFixed(args[1]) : el.value;
    },
    '@set-value': function (el, ev, args) {
      document.getElementById(args[0]).value = args[1];
    },
    '@noop': function () {},
  };

  function run(el, ev, type) {
    var names = el.getAttribute('data-on-' + type).split(/\s+/).filter(Boolean);
    var raw = el.getAttribute('data-args-' + type);
    var args = raw ? JSON.parse(raw) : [];
    if (el.hasAttribute('data-prevent-' + type)) ev.preventDefault();
    try {
      if (names.length === 1 && BUILTINS[names[0]]) {
        BUILTINS[names[0]](el, ev, args);
      } else if (names.length === 1) {
        call(names[0], args.map(function (a) { return token(a, el, ev); }));
      } else {
        names.forEach(function (n) { call(n, []); });
      }
    } catch (err) {
      console.error(err);
    }
  }

  function onBubbling(ev) {
    var type = ev.type;
    for (var el = ev.target; el && el.nodeType === 1; el = el.parentElement) {
      if (el.hasAttribute('data-on-' + type)) {
        run(el, ev, type);
        if (el.hasAttribute('data-stop-' + type)) return;
      }
    }
  }

  function onDirect(ev) {
    var el = ev.target;
    if (el && el.nodeType === 1 && el.hasAttribute('data-on-' + ev.type)) run(el, ev, ev.type);
  }

  BUBBLING.forEach(function (t) { document.addEventListener(t, onBubbling); });
  DIRECT.forEach(function (t) { document.addEventListener(t, onDirect, true); });

  window.svcsOn = svcsOn;
  window.SvcsInlineEvents = { resolve: resolve, token: token, BUILTINS: BUILTINS };
})();
