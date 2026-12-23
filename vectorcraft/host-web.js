/*
 * window.CameoHost for VectorCraft. The panel runs in a browser tab and talks
 * to helper/cameo_helper/web.py on this computer; cep/js/host-illustrator.js is
 * the other implementation.
 */

(function () {
  "use strict";

  var STOPPED = "Send to Silhouette has stopped. Open it again to carry on.";

  // The secret arrives in the URL fragment. Keep it for reloads, and take it out
  // of the address bar.
  var match = /[#&]t=([^&]+)/.exec(window.location.hash);
  if (match) {
    window.sessionStorage.setItem("cameo-token", match[1]);
    window.history.replaceState(null, "", window.location.pathname);
  }
  var token = window.sessionStorage.getItem("cameo-token") || "";

  // Tells the server which tabs are open, so it can stop when the last closes.
  var page = Date.now().toString(36) + Math.random().toString(36).slice(2);

  function post(path, body) {
    body = body || {};
    body.page = page;
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cameo-Token": token },
      body: JSON.stringify(body),
      keepalive: path === "/api/bye" // still sent while the tab is closing
    }).then(function (response) {
      if (response.status === 403) {
        throw new Error("This tab is from an earlier run. Open Send to Silhouette again.");
      }
      if (!response.ok) {
        throw new Error("The helper refused the request (HTTP " + response.status + ").");
      }
      return response;
    }, function () {
      throw new Error(STOPPED);
    });
  }

  /* Read the helper's messages, one JSON object per line, as they arrive. */
  function readReply(response, onEvent) {
    var reader = response.body.getReader();
    var decoder = new TextDecoder();
    var buffer = "";

    function next() {
      return reader.read().then(function (chunk) {
        if (chunk.done) throw new Error(STOPPED);
        buffer += decoder.decode(chunk.value, { stream: true });

        var lines = buffer.split("\n");
        buffer = lines.pop();
        for (var i = 0; i < lines.length; i++) {
          var message = JSON.parse(lines[i]);
          if (message.event) {
            if (onEvent) onEvent(message);
          } else if (message.ok) {
            return message.result;
          } else {
            var error = new Error(message.error.message);
            error.kind = message.error.kind;
            throw error;
          }
        }
        return next();
      });
    }

    return next();
  }

  var client = {
    isSupported: function () {
      return !!(window.fetch && window.TextDecoder && window.ReadableStream);
    },
    start: function () {
      return post("/api/alive").then(function () { return { mode: "web" }; });
    },
    stop: function () {},
    call: function (method, params, onEvent) {
      return post("/api/rpc", { method: method, params: params || {} })
        .then(function (response) { return readReply(response, onEvent); });
    }
  };

  window.CameoHost = {
    appName: "VectorCraft",
    unsupportedMessage:
      "This browser is too old for the panel. Use a current Safari, Chrome or Firefox.",
    usbHint: "Try: brew install libusb, then open Send to Silhouette again.",
    createClient: function () { return client; },
    isLightTheme: function () {
      return window.matchMedia("(prefers-color-scheme: light)").matches;
    },
    // Kept by the helper: the page's address changes on every run, so the
    // browser's own storage would start empty each time.
    storage: {
      load: function () {
        return post("/api/settings")
          .then(function (response) { return response.json(); })
          .catch(function () { return {}; });
      },
      save: function (settings) {
        post("/api/settings", { save: settings }).catch(ignore);
      }
    },
    extract: function () {
      return post("/api/extract").then(function (response) { return response.json(); });
    }
  };

  function ignore() {}

  document.body.classList.add("web-host");
  window.setInterval(function () { post("/api/alive").catch(ignore); }, 20000);
  window.addEventListener("pagehide", function () { post("/api/bye").catch(ignore); });
  window.addEventListener("pageshow", function () { post("/api/alive").catch(ignore); });
})();
