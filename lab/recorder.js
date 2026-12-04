/* Lab recorder: installed by the bait page's own <script src> in <head>, so it
 * runs before the page renders. It only observes (no API is replaced) and keeps
 * everything it sees until window.__labDump() is called after the gestures.
 * Research tool for local runs only - not a submission. */
(function () {
  if (window.__labInstalled) return;
  window.__labInstalled = true;

  var T0 = performance.now();
  var now = function () { return Math.round(performance.now() - T0); };
  var cut = function (s, n) { s = String(s == null ? "" : s); return s.length > n ? s.slice(0, n) + "…(" + s.length + ")" : s; };
  var LIMIT = 4000;
  var log = { muts: [], msgs: [], errs: [], vis: [], focus: [], ready: [], samples: [], csp: [], extUrls: {} };

  var GROUPS = ["ad_blockers", "network_vpn", "developer_tools", "media_video",
    "capture_recording", "save_research", "tabs_workflow", "identity_security"];
  GROUPS.forEach(function (g) { window["detect_" + g] = async function () { return {}; }; });

  function noteExt(s) {
    if (!s) return;
    var m = String(s).match(/chrome-extension:\/\/[a-p]{32}\/[^\s"')]*/g);
    if (m) m.forEach(function (u) { log.extUrls[cut(u, 200)] = (log.extUrls[cut(u, 200)] || 0) + 1; });
  }

  function attrsOf(el, max) {
    var out = {};
    if (!el || !el.attributes) return out;
    for (var i = 0; i < el.attributes.length; i++) {
      var a = el.attributes[i];
      out[a.name] = cut(a.value, max || 160);
      noteExt(a.value);
    }
    return out;
  }

  function desc(n) {
    if (!n) return null;
    if (n.nodeType === 3) return { text: cut(n.nodeValue, 80) };
    if (n.nodeType !== 1) return { nodeType: n.nodeType };
    var d = { tag: n.tagName.toLowerCase(), attrs: attrsOf(n, 120) };
    if (n.shadowRoot) d.shadow = "open";
    if (n.tagName === "SCRIPT") { d.src = n.src || ""; d.code = cut(n.textContent, 300); noteExt(n.src); noteExt(n.textContent); }
    if (n.tagName === "STYLE") { d.css = cut(n.textContent, 600); d.cssLen = (n.textContent || "").length; noteExt(n.textContent); }
    if (n.tagName === "LINK") { d.href = n.href; noteExt(n.href); }
    if (n.tagName === "IFRAME") { d.src = n.src; noteExt(n.src); }
    if (n.children && n.children.length) d.kids = n.children.length;
    return d;
  }

  function where(n) {
    if (!n || n.nodeType !== 1) return n && n.nodeName;
    var s = n.tagName.toLowerCase();
    if (n.id) s += "#" + n.id;
    if (n.className && typeof n.className === "string") s += "." + n.className.trim().split(/\s+/).slice(0, 3).join(".");
    return s;
  }

  try {
    new MutationObserver(function (list) {
      list.forEach(function (m) {
        if (log.muts.length >= LIMIT) return;
        var e = { t: now(), type: m.type, at: where(m.target) };
        if (m.type === "attributes") {
          e.attr = m.attributeName;
          e.old = cut(m.oldValue, 120);
          try { e.val = cut(m.target.getAttribute(m.attributeName), 160); noteExt(e.val); } catch (x) {}
        } else if (m.type === "childList") {
          if (m.addedNodes.length) e.added = Array.prototype.slice.call(m.addedNodes, 0, 8).map(desc);
          if (m.removedNodes.length) e.removed = Array.prototype.slice.call(m.removedNodes, 0, 8).map(desc);
        }
        log.muts.push(e);
      });
    }).observe(document, { childList: true, subtree: true, attributes: true, attributeOldValue: true });
  } catch (x) { log.errs.push({ t: now(), mo: String(x) }); }

  window.addEventListener("message", function (e) {
    if (log.msgs.length >= 400) return;
    var data;
    try { data = cut(typeof e.data === "string" ? e.data : JSON.stringify(e.data), 400); } catch (x) { data = "<" + typeof e.data + ">"; }
    log.msgs.push({ t: now(), origin: e.origin, src: e.source === window ? "self" : (e.source ? "other" : "null"), data: data, ports: e.ports ? e.ports.length : 0 });
  }, true);
  window.addEventListener("error", function (e) {
    if (log.errs.length >= 200) return;
    var t = e.target;
    log.errs.push({ t: now(), msg: cut(e.message, 200), file: cut(e.filename, 160), el: t && t !== window ? where(t) : null, src: t && (t.src || t.href) || null });
  }, true);
  document.addEventListener("securitypolicyviolation", function (e) {
    log.csp.push({ t: now(), dir: e.violatedDirective, uri: cut(e.blockedURI, 160) });
  }, true);
  document.addEventListener("visibilitychange", function () { log.vis.push({ t: now(), state: document.visibilityState }); }, true);
  window.addEventListener("focus", function () { log.focus.push({ t: now(), ev: "focus" }); }, true);
  window.addEventListener("blur", function () { log.focus.push({ t: now(), ev: "blur" }); }, true);
  document.addEventListener("readystatechange", function () { log.ready.push({ t: now(), s: document.readyState }); }, true);
  window.addEventListener("load", function () { log.ready.push({ t: now(), s: "load" }); }, true);

  var resources = [];
  try {
    new PerformanceObserver(function (list) {
      list.getEntries().forEach(function (r) {
        noteExt(r.name);
        if (resources.length < 400) resources.push({ t: Math.round(r.startTime), name: cut(r.name, 200), type: r.initiatorType, status: r.responseStatus, size: r.transferSize, dur: Math.round(r.duration) });
      });
    }).observe({ type: "resource", buffered: true });
  } catch (x) {}

  var WATCH = ["html", "body", "#ad-banner", ".adsbygoogle", ".ad-slot", "#cookie-consent", "#username", "#password", "#notes", "#rich-editor", "#chart", "#login-form", ".bait-header", "a[href*=youtube]", "img"];
  var PROPS = ["display", "visibility", "opacity", "height", "width", "background-color", "background-image", "color", "filter", "font-family", "outline-style", "border-top-color", "padding-right", "position", "z-index", "color-scheme", "caret-color", "cursor", "transform"];
  function styleState() {
    var st = {};
    WATCH.forEach(function (sel) {
      var el = document.querySelector(sel);
      if (!el) { st[sel] = null; return; }
      var cs = getComputedStyle(el), o = {};
      PROPS.forEach(function (p) { o[p] = cs.getPropertyValue(p); });
      o.box = [el.offsetWidth, el.offsetHeight];
      st[sel] = o;
    });
    st.nodes = document.getElementsByTagName("*").length;
    st.sheets = document.styleSheets.length;
    st.adopted = document.adoptedStyleSheets ? document.adoptedStyleSheets.length : -1;
    return st;
  }
  var lastSample = "";
  var sampler = setInterval(function () {
    try {
      var s = styleState(), k = JSON.stringify(s);
      if (k !== lastSample) { log.samples.push({ t: now(), s: s }); lastSample = k; }
      if (log.samples.length > 60) clearInterval(sampler);
    } catch (x) {}
  }, 250);

  var startKeys = [];
  try { startKeys = Object.getOwnPropertyNames(window); } catch (x) {}

  function isNative(f) {
    try {
      if (typeof f !== "function") return typeof f;
      var s = Function.prototype.toString.call(f);
      return (s.indexOf("[native code]") >= 0 ? "N" : "J") + ("prototype" in f ? "p" : "") + ":" + f.name + "/" + f.length + (s.indexOf("[native code]") >= 0 ? "" : ":" + cut(s, 140));
    } catch (x) { return "err:" + String(x).slice(0, 60); }
  }
  function getterOf(proto, key) {
    try {
      var d = Object.getOwnPropertyDescriptor(proto, key);
      if (!d) return "nodesc";
      return (d.get ? "g=" + isNative(d.get) : "") + (d.set ? " s=" + isNative(d.set) : "") + (d.value !== undefined ? " v=" + (typeof d.value === "function" ? isNative(d.value) : typeof d.value) : "");
    } catch (x) { return "err"; }
  }
  function nativeReport() {
    var W = window, r = {};
    var fns = {
      fetch: W.fetch, xhrOpen: W.XMLHttpRequest && XMLHttpRequest.prototype.open, xhrSend: W.XMLHttpRequest && XMLHttpRequest.prototype.send,
      xhrSetHeader: W.XMLHttpRequest && XMLHttpRequest.prototype.setRequestHeader, WebSocket: W.WebSocket, EventSource: W.EventSource,
      sendBeacon: navigator.sendBeacon, pushState: history.pushState, replaceState: history.replaceState, open: W.open,
      alert: W.alert, confirm: W.confirm, prompt: W.prompt, Notification: W.Notification,
      attachShadow: Element.prototype.attachShadow, requestFullscreen: Element.prototype.requestFullscreen,
      addEventListener: EventTarget.prototype.addEventListener, removeEventListener: EventTarget.prototype.removeEventListener,
      dispatchEvent: EventTarget.prototype.dispatchEvent, createElement: Document.prototype.createElement,
      appendChild: Node.prototype.appendChild, insertBefore: Node.prototype.insertBefore, setAttribute: Element.prototype.setAttribute,
      MutationObserver: W.MutationObserver, IntersectionObserver: W.IntersectionObserver, ResizeObserver: W.ResizeObserver,
      fnToString: Function.prototype.toString, defineProperty: Object.defineProperty, jsonStringify: JSON.stringify, jsonParse: JSON.parse,
      promiseThen: Promise.prototype.then, consoleLog: console.log, consoleError: console.error, postMessage: W.postMessage,
      setItem: Storage.prototype.setItem, getItem: Storage.prototype.getItem, execCommand: Document.prototype.execCommand,
      getSelection: W.getSelection, raf: W.requestAnimationFrame, setTimeout: W.setTimeout, setInterval: W.setInterval,
      perfNow: Performance.prototype.now, getRandomValues: Crypto.prototype.getRandomValues,
      toDataURL: HTMLCanvasElement.prototype.toDataURL, toBlob: HTMLCanvasElement.prototype.toBlob,
      getImageData: CanvasRenderingContext2D.prototype.getImageData, measureText: CanvasRenderingContext2D.prototype.measureText,
      fillText: CanvasRenderingContext2D.prototype.fillText, glGetParameter: WebGLRenderingContext.prototype.getParameter,
      glReadPixels: WebGLRenderingContext.prototype.readPixels, getChannelData: W.AudioBuffer && AudioBuffer.prototype.getChannelData,
      AudioContext: W.AudioContext, OfflineAudioContext: W.OfflineAudioContext,
      createMediaElementSource: W.BaseAudioContext && BaseAudioContext.prototype.createMediaElementSource,
      createGain: W.BaseAudioContext && BaseAudioContext.prototype.createGain,
      mediaPlay: HTMLMediaElement.prototype.play, mediaPause: HTMLMediaElement.prototype.pause, canPlayType: HTMLMediaElement.prototype.canPlayType,
      isTypeSupported: W.MediaSource && MediaSource.isTypeSupported, requestPiP: W.HTMLVideoElement && HTMLVideoElement.prototype.requestPictureInPicture,
      getUserMedia: navigator.mediaDevices && MediaDevices.prototype.getUserMedia, getDisplayMedia: navigator.mediaDevices && MediaDevices.prototype.getDisplayMedia,
      enumerateDevices: navigator.mediaDevices && MediaDevices.prototype.enumerateDevices,
      RTCPeerConnection: W.RTCPeerConnection, createOffer: W.RTCPeerConnection && RTCPeerConnection.prototype.createOffer,
      setLocalDescription: W.RTCPeerConnection && RTCPeerConnection.prototype.setLocalDescription,
      getCurrentPosition: W.Geolocation && Geolocation.prototype.getCurrentPosition, watchPosition: W.Geolocation && Geolocation.prototype.watchPosition,
      getTimezoneOffset: Date.prototype.getTimezoneOffset, resolvedOptions: Intl.DateTimeFormat.prototype.resolvedOptions, DateCtor: W.Date,
      permissionsQuery: W.Permissions && Permissions.prototype.query, speak: W.speechSynthesis && SpeechSynthesis.prototype.speak,
      getVoices: W.speechSynthesis && SpeechSynthesis.prototype.getVoices, clipboardWrite: W.Clipboard && Clipboard.prototype.writeText,
      formSubmit: HTMLFormElement.prototype.submit, anchorClick: HTMLElement.prototype.click, getBattery: navigator.getBattery,
      getComputedStyle: W.getComputedStyle, querySelector: Document.prototype.querySelector, matchMedia: W.matchMedia,
      cryptoDigest: W.SubtleCrypto && SubtleCrypto.prototype.digest, WebAssemblyInstantiate: W.WebAssembly && WebAssembly.instantiate
    };
    Object.keys(fns).forEach(function (k) { r[k] = isNative(fns[k]); });
    var getters = [
      [Navigator.prototype, "userAgent"], [Navigator.prototype, "platform"], [Navigator.prototype, "languages"], [Navigator.prototype, "language"],
      [Navigator.prototype, "hardwareConcurrency"], [Navigator.prototype, "deviceMemory"], [Navigator.prototype, "webdriver"], [Navigator.prototype, "plugins"],
      [Navigator.prototype, "appVersion"], [Navigator.prototype, "vendor"], [Navigator.prototype, "userAgentData"], [Navigator.prototype, "connection"],
      [Navigator.prototype, "doNotTrack"], [Navigator.prototype, "globalPrivacyControl"], [Navigator.prototype, "maxTouchPoints"],
      [Screen.prototype, "width"], [Screen.prototype, "height"], [Screen.prototype, "colorDepth"], [Document.prototype, "hidden"],
      [Document.prototype, "visibilityState"], [Document.prototype, "cookie"], [Document.prototype, "referrer"], [HTMLElement.prototype, "offsetWidth"],
      [HTMLElement.prototype, "offsetHeight"], [HTMLMediaElement.prototype, "volume"], [HTMLMediaElement.prototype, "muted"], [HTMLMediaElement.prototype, "playbackRate"],
      [HTMLInputElement.prototype, "value"], [HTMLIFrameElement.prototype, "contentWindow"], [Element.prototype, "innerHTML"], [Node.prototype, "textContent"],
      [Document.prototype, "fullscreenElement"], [Document.prototype, "pictureInPictureEnabled"], [Document.prototype, "pictureInPictureElement"]
    ];
    getters.forEach(function (g) { r["get:" + (g[0].constructor ? g[0].constructor.name : "?") + "." + g[1]] = getterOf(g[0], g[1]); });
    r.windowDevicePixelRatio = getterOf(window, "devicePixelRatio");
    return r;
  }

  function outline(root, depth, budget) {
    var out = [];
    var walk = function (el, d) {
      if (!el || budget.n <= 0) return;
      for (var c = el.firstElementChild; c && budget.n > 0; c = c.nextElementSibling) {
        budget.n--;
        var item = { d: d, tag: c.tagName.toLowerCase(), attrs: attrsOf(c, 100) };
        if (c.shadowRoot) {
          item.shadow = true;
          var inner = [];
          var b2 = { n: 80 };
          var w2 = function (e2, dd) {
            for (var k = e2.firstElementChild; k && b2.n > 0; k = k.nextElementSibling) {
              b2.n--;
              inner.push({ d: dd, tag: k.tagName.toLowerCase(), attrs: attrsOf(k, 80), txt: cut((k.childElementCount ? "" : k.textContent || "").trim(), 60) });
              if (dd < 6) w2(k, dd + 1);
            }
          };
          w2(c.shadowRoot, 0);
          item.shadowKids = inner;
        }
        if (c.tagName === "STYLE") { item.css = cut(c.textContent, 800); noteExt(c.textContent); }
        if (c.tagName === "SCRIPT") { item.code = cut(c.textContent, 200); }
        if (!c.childElementCount) item.txt = cut((c.textContent || "").trim(), 60);
        out.push(item);
        if (d < depth) walk(c, d + 1);
      }
    };
    walk(root, 0);
    return out;
  }

  function sheetsReport() {
    var out = [];
    var add = function (sh, kind) {
      var o = { kind: kind, href: sh.href || null, owner: sh.ownerNode ? where(sh.ownerNode) : null, media: sh.media ? sh.media.mediaText : "" };
      try {
        var rules = sh.cssRules;
        o.n = rules.length;
        o.first = [];
        for (var i = 0; i < rules.length && o.first.length < 25; i++) o.first.push(cut(rules[i].cssText, 160));
        for (var j = 0; j < rules.length; j++) noteExt(rules[j].cssText);
      } catch (x) { o.err = String(x).slice(0, 80); }
      out.push(o);
    };
    for (var i = 0; i < document.styleSheets.length; i++) add(document.styleSheets[i], "doc");
    (document.adoptedStyleSheets || []).forEach(function (s) { add(s, "adopted"); });
    return out;
  }

  function withTimeout(p, ms, label) {
    return Promise.race([p, new Promise(function (res) { setTimeout(function () { res({ timeout: label || true }); }, ms); })]);
  }

  var PROBE_PATHS = ["/ads.js", "/ad.js", "/adsbygoogle.js", "/pagead/js/adsbygoogle.js", "/advertisement.js", "/ads/ad.js", "/adserver/ad.js",
    "/adframe.js", "/banner_ads.js", "/adv/banner.gif", "/doubleclick.js", "/googleads.js", "/prebid.js", "/analytics.js", "/ga.js", "/gtag/js",
    "/gtm.js", "/fbevents.js", "/pixel.gif", "/tracking.js", "/beacon.js", "/collect?v=1&tid=UA-1-1", "/ad_banner.png", "/ads/300x250.png",
    "/sponsor.js", "/popunder.js", "/cookieconsent.min.js", "/cookie-law-info.js", "/onetrust.js", "/cookie-banner.js", "/gdpr.js",
    "/adblock-detect.js", "/fuckadblock.js", "/ads/ads.js?adtype=banner", "/ad?ad_unit=1", "/advert/", "/affiliate.js", "/stats.php", "/piwik.js", "/matomo.js",
    "/adsense.js", "/adserver.js", "/advertising.js", "/js/ads.js", "/banners/ad.gif", "/show_ads.js", "/pubads.js", "/gpt.js", "/criteo.js", "/taboola.js",
    "/outbrain.js", "/hotjar.js", "/clarity.js", "/mixpanel.js", "/segment.js", "/amplitude.js", "/heap.js", "/optimizely.js", "/newrelic.js",
    "/consent.js", "/cmp.js", "/cookiebot.js", "/uc.js", "/didomi.js", "/trustarc.js", "/osano.js", "/cookie-notice.js", "/cookieconsent.js",
    "/wp-content/plugins/cookie-notice/js/front.js", "/youtubei/v1/player/ad_break", "/api/stats/ads", "/pagead/viewthroughconversion/1/",
    "/ptracking", "/log_event", "/generate_204", "/adview", "/sw.js", "/favicon.ico"];

  var COSMETIC = ["div.ad", "div.ads", "div.advert", "div.advertisement", "div.ad-banner", "div.ad-container", "div.ad-slot", "div.adsbox",
    "div.sponsored", "div.banner-ad", "div#ad", "div#ads", "div#banner_ad", "div#adsense", "ins.adsbygoogle", "div[data-ad-slot]",
    "div.cookie-banner", "div#cookie-notice", "div.cc-window", "div#onetrust-banner-sdk", "div.cookie-consent", "div#CybotCookiebotDialog",
    "div.gdpr", "div.qc-cmp2-container", "div.fc-consent-root", "div#cookie-law-info-bar", "div.cookie-notice", "div#gdpr-cookie-message",
    "div.video-ads", "div.ytp-ad-module", "div#player-ads", "div.adthrive", "div.taboola", "div.OUTBRAIN", "div#google_ads_iframe_1",
    "div.pub_300x250", "div.textads", "div.adsbygoogle", "div#ad-top", "div.sidebar-ad", "div.ad-wrapper", "div.amp-ad", "div.promoted"];
  function mk(sel) {
    var m = sel.match(/^([a-z0-9-]+)(?:#([\w-]+))?(?:\.([\w.-]+))?(?:\[([\w-]+)\])?$/i);
    var el = document.createElement(m ? m[1] : "div");
    if (m && m[2]) el.id = m[2];
    if (m && m[3]) el.className = m[3].split(".").join(" ");
    if (m && m[4]) el.setAttribute(m[4], "1");
    el.textContent = "x";
    el.style.width = "20px"; el.style.height = "20px";
    return el;
  }
  async function cosmeticProbe() {
    var box = document.createElement("div");
    box.setAttribute("data-lab", "probe");
    var items = COSMETIC.map(function (sel) { var e = mk(sel); box.appendChild(e); return [sel, e]; });
    (document.body || document.documentElement).appendChild(box);
    await new Promise(function (r) { requestAnimationFrame(function () { requestAnimationFrame(function () { setTimeout(r, 400); }); }); });
    var out = {};
    items.forEach(function (it) {
      var cs = getComputedStyle(it[1]);
      var v = cs.display + "/" + cs.visibility + "/" + it[1].offsetHeight + (it[1].isConnected ? "" : "/removed");
      if (v !== "block/visible/20" && v !== "inline/visible/0") out[it[0]] = v; else out[it[0]] = "ok";
      if (it[0].indexOf("ins.") === 0) out[it[0]] = v;
    });
    box.remove();
    return out;
  }

  async function probeFetch(path) {
    var t = performance.now();
    try {
      var r = await withTimeout(fetch(path, { cache: "no-store", credentials: "omit" }), 2500, "t");
      if (r && r.timeout) return "timeout";
      return "s" + r.status + "@" + Math.round(performance.now() - t);
    } catch (e) { return "X:" + cut(e && e.message, 40) + "@" + Math.round(performance.now() - t); }
  }
  function probeEl(tag, path) {
    return new Promise(function (res) {
      var t = performance.now(), el = document.createElement(tag), done = false;
      var fin = function (v) { if (done) return; done = true; try { el.remove(); } catch (x) {} res(v + "@" + Math.round(performance.now() - t)); };
      el.onload = function () { fin("load"); };
      el.onerror = function () { fin("err"); };
      setTimeout(function () { fin("timeout"); }, 2500);
      if (tag === "img") el.src = path; else { el.src = path; el.async = true; }
      (document.body || document.documentElement).appendChild(el);
    });
  }

  async function rtcReport() {
    if (typeof RTCPeerConnection !== "function") return { rtc: "none" };
    var cands = [];
    try {
      var pc = new RTCPeerConnection({ iceServers: [] });
      pc.createDataChannel("x");
      pc.onicecandidate = function (e) { if (e.candidate) cands.push(cut(e.candidate.candidate.replace(/\d+\.\d+\.\d+\.\d+/g, "IP"), 120)); };
      var offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await new Promise(function (r) { setTimeout(r, 900); });
      var st = pc.iceGatheringState;
      pc.close();
      return { cands: cands, state: st };
    } catch (e) { return { err: cut(e && e.message, 80), cands: cands }; }
  }

  function voicesReport() {
    return new Promise(function (res) {
      try {
        if (!window.speechSynthesis) return res("none");
        var got = function () { var v = speechSynthesis.getVoices(); return v.map(function (x) { return x.name + "|" + x.lang + "|" + (x.localService ? "L" : "R") + "|" + x.voiceURI; }); };
        var v = got();
        if (v.length) return res(v);
        speechSynthesis.addEventListener("voiceschanged", function () { res(got()); });
        setTimeout(function () { res(got()); }, 800);
      } catch (e) { res("err:" + e); }
    });
  }

  function navReport() {
    var n = navigator, o = {};
    ["userAgent", "appVersion", "platform", "vendor", "language", "hardwareConcurrency", "deviceMemory", "webdriver", "maxTouchPoints", "doNotTrack",
      "globalPrivacyControl", "cookieEnabled", "onLine", "pdfViewerEnabled", "product", "productSub"].forEach(function (k) { try { o[k] = String(n[k]); } catch (x) { o[k] = "err"; } });
    try { o.languages = String(n.languages); } catch (x) {}
    try { o.plugins = Array.prototype.map.call(n.plugins, function (p) { return p.name; }); } catch (x) {}
    try { o.mimeTypes = n.mimeTypes.length; } catch (x) {}
    try { o.uaData = n.userAgentData ? { brands: n.userAgentData.brands.map(function (b) { return b.brand + " " + b.version; }), mobile: n.userAgentData.mobile, platform: n.userAgentData.platform } : null; } catch (x) {}
    try { o.connection = n.connection ? { type: n.connection.effectiveType, rtt: n.connection.rtt, down: n.connection.downlink, save: n.connection.saveData } : null; } catch (x) {}
    try { o.tz = Intl.DateTimeFormat().resolvedOptions().timeZone; o.tzOffset = new Date().getTimezoneOffset(); o.locale = Intl.DateTimeFormat().resolvedOptions().locale; } catch (x) {}
    try { o.screen = [screen.width, screen.height, screen.availWidth, screen.availHeight, screen.colorDepth, devicePixelRatio, innerWidth, innerHeight, outerWidth, outerHeight, screenX, screenY]; } catch (x) {}
    try { o.dark = matchMedia("(prefers-color-scheme: dark)").matches; o.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches; o.contrast = matchMedia("(prefers-contrast: more)").matches; } catch (x) {}
    try { o.chrome = typeof window.chrome === "object" && window.chrome ? Object.keys(window.chrome).sort() : String(typeof window.chrome); } catch (x) {}
    try { o.chromeRuntime = window.chrome && window.chrome.runtime ? Object.keys(window.chrome.runtime).sort() : null; } catch (x) {}
    try { o.historyLen = history.length; o.frames = window.length; o.hasFocus = document.hasFocus(); o.visibility = document.visibilityState; } catch (x) {}
    try { o.fonts = []; document.fonts.forEach(function (f) { o.fonts.push(f.family + "|" + f.status); }); } catch (x) {}
    try { o.canvasRepeat = (function () { var c = document.createElement("canvas"); c.width = 60; c.height = 20; var g = c.getContext("2d"); g.fillStyle = "#f60"; g.fillRect(0, 0, 60, 20); g.fillStyle = "#069"; g.font = "11px Arial"; g.fillText("lab", 2, 12); return c.toDataURL() === c.toDataURL(); })(); } catch (x) {}
    try { o.audioSilent = new AudioBuffer({ length: 128, sampleRate: 44100 }).getChannelData(0).every(function (v) { return v === 0; }); } catch (x) {}
    try { o.docKeys = Object.getOwnPropertyNames(document); } catch (x) {}
    try { o.htmlProps = Object.getOwnPropertyNames(document.documentElement); } catch (x) {}
    try { o.bodyProps = document.body ? Object.getOwnPropertyNames(document.body) : null; } catch (x) {}
    try { o.inputProps = ["#username", "#password", "#notes", "#rich-editor"].map(function (s) { var e = document.querySelector(s); return e ? Object.getOwnPropertyNames(e).join(",") : null; }); } catch (x) {}
    try { o.winSymbols = Object.getOwnPropertySymbols(window).map(String); } catch (x) {}
    try { o.customElements = typeof customElements.getName === "function" ? "has-getName" : "no"; } catch (x) {}
    try { o.ls = Object.keys(localStorage); o.ss = Object.keys(sessionStorage); o.cookie = document.cookie; } catch (x) {}
    try { o.selection = String(getSelection()); o.active = where(document.activeElement); } catch (x) {}
    try { o.pseudo = ["#username", "#password", "#notes", "#rich-editor", "body", "html"].map(function (s) { var e = document.querySelector(s); if (!e) return null; var a = getComputedStyle(e, "::before"), b = getComputedStyle(e, "::after"); return [a.content, a.backgroundImage, b.content, b.backgroundImage].join(" | "); }); } catch (x) {}
    return o;
  }

  window.__labDump = async function () {
    var out = { tDump: now(), startKeys: startKeys.length };
    try { out.winKeys = Object.getOwnPropertyNames(window); } catch (x) { out.winKeys = []; }
    try { out.native = nativeReport(); } catch (x) { out.nativeErr = String(x); }
    try { out.nav = navReport(); } catch (x) { out.navErr = String(x); }
    try { out.htmlAttrs = attrsOf(document.documentElement, 200); out.bodyAttrs = attrsOf(document.body, 200); out.headKids = Array.prototype.map.call(document.head.children, desc); } catch (x) {}
    try { out.dom = outline(document.documentElement, 14, { n: 1500 }); } catch (x) { out.domErr = String(x); }
    try { out.sheets = sheetsReport(); } catch (x) { out.sheetsErr = String(x); }
    try { out.style = styleState(); } catch (x) {}
    var probes = {};
    try {
      var res = await Promise.all(PROBE_PATHS.map(function (p) { return probeFetch(p); }));
      PROBE_PATHS.forEach(function (p, i) { probes["fetch " + p] = res[i]; });
      var elProbes = [["script", "/ads.js"], ["script", "/adsbygoogle.js"], ["script", "/analytics.js"], ["script", "/cookieconsent.min.js"], ["script", "/prebid.js"],
        ["img", "/ad_banner.png"], ["img", "/pixel.gif"], ["img", "/ads/300x250.png"], ["img", "/adv/banner.gif"], ["img", "/collect?v=1&tid=UA-1-1"]];
      var er = await Promise.all(elProbes.map(function (x) { return probeEl(x[0], x[1]); }));
      elProbes.forEach(function (x, i) { probes[x[0] + " " + x[1]] = er[i]; });
      probes["cors 127.0.0.1"] = await (async function () { try { var r = await withTimeout(fetch("https://127.0.0.1:" + location.port + location.pathname, { mode: "cors", cache: "no-store" }), 2500, "t"); return r && r.timeout ? "timeout" : "s" + r.status; } catch (e) { return "X:" + cut(e.message, 40); } })();
    } catch (x) { probes.err = String(x); }
    out.probes = probes;
    try { out.cosmetic = await withTimeout(cosmeticProbe(), 3000, "cos"); } catch (x) { out.cosmetic = String(x); }
    try { out.idb = await withTimeout(indexedDB.databases().then(function (l) { return l.map(function (x) { return x.name; }); }), 1500, "idb"); } catch (x) { out.idb = String(x); }
    try { out.rtc = await withTimeout(rtcReport(), 2500, "rtc"); } catch (x) { out.rtc = String(x); }
    try { out.voices = await withTimeout(voicesReport(), 1500, "voices"); } catch (x) {}
    out.resources = resources.slice();
    try { performance.getEntriesByType("resource").forEach(function (r) { noteExt(r.name); }); } catch (x) {}
    out.log = log;
    out.tEnd = now();
    return out;
  };
})();
