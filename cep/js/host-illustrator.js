/*
 * The Illustrator side of the panel: everything main.js needs from the app it
 * is running in, exposed as window.CameoHost. vectorcraft/host-web.js is the
 * other implementation.
 */

/* global CSInterface, SystemPath, CameoHelper, cep_node */

(function () {
  "use strict";

  var csInterface = new CSInterface();

  /* Run an ExtendScript function and parse its JSON reply. */
  function evalScript(code) {
    return new Promise(function (resolve, reject) {
      csInterface.evalScript(code, function (raw) {
        if (raw === "EvalScript error.") {
          reject(new Error("Illustrator could not run the panel's script."));
          return;
        }
        try {
          resolve(JSON.parse(raw));
        } catch (e) {
          reject(new Error("Unexpected reply from Illustrator: " + raw));
        }
      });
    });
  }

  function readExtractFile(filePath) {
    var nodeRequire = (typeof require === "function")
      ? require
      : (typeof cep_node !== "undefined" ? cep_node.require : null);
    var fs = nodeRequire("fs");
    var text = fs.readFileSync(filePath, "utf8");
    try {
      fs.unlinkSync(filePath);
    } catch (e) { /* a leftover temp file is not worth failing the cut over */ }
    return JSON.parse(text);
  }

  window.CameoHost = {
    appName: "Illustrator",

    unsupportedMessage:
      "This panel needs Node, which Illustrator did not enable. Reinstall the " +
      "extension, or check --enable-nodejs in its manifest.",

    usbHint: "Try: brew install libusb, then re-run scripts/dev-install.sh.",

    createClient: function () {
      return new CameoHelper.Client(
        csInterface.getSystemPath(SystemPath.EXTENSION)
      );
    },

    /* true or false, or null when Illustrator does not say. */
    isLightTheme: function () {
      try {
        var info = csInterface.getHostEnvironment().appSkinInfo;
        var bg = info.panelBackgroundColor.color;
        // CEP reports 0-255 per channel; anything bright is the light theme.
        return (bg.red + bg.green + bg.blue) / 3 > 127;
      } catch (e) {
        return null;
      }
    },

    /* The panel's remembered settings. Losing them must never stop a cut. */
    storage: {
      load: function () {
        try {
          return Promise.resolve(
            JSON.parse(window.localStorage.getItem("cameo-settings")) || {}
          );
        } catch (e) {
          return Promise.resolve({});
        }
      },
      save: function (settings) {
        try {
          window.localStorage.setItem("cameo-settings", JSON.stringify(settings));
        } catch (e) { /* storage full or turned off */ }
      }
    },

    /* The cut geometry: see collect() in host/extract.jsx for its shape. */
    extract: function () {
      return evalScript('cameoExtractGeometry("{}")').then(function (summary) {
        if (!summary.ok) throw new Error(summary.error || "Could not read the artwork.");
        return readExtractFile(summary.file);
      });
    }
  };
})();
