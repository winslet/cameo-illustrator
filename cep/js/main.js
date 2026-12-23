/*
 * Panel logic, shared by every host. Artwork comes from window.CameoHost
 * (js/host-illustrator.js inside Illustrator, vectorcraft/host-web.js in a
 * browser), and the cutter is driven through the client the host creates.
 */

(function () {
  "use strict";

  var host = window.CameoHost;
  var client = null;
  var mediaPresets = [];
  var busy = false;
  var refusedJob = null; // a job held back because part of it would not be cut

  var el = {};
  ["device-dot", "device-name", "refresh", "banner", "media", "preset-summary",
   "cap-swatch", "speed", "pressure", "depth", "toolholder", "passes",
   "offset-x", "offset-y", "mat", "margin-note", "matless", "mirror", "bbox-only",
   "dry-run", "warnings", "status", "progress-track", "progress-bar",
   "preview", "send", "cancel", "preview-overlay", "preview-body",
   "preview-meta", "preview-close"].forEach(function (id) {
    el[id] = document.getElementById(id);
  });

  var SLIDERS = ["speed", "pressure", "depth"];
  SLIDERS.forEach(function (id) {
    ["-value", "-min", "-max", "-reset"].forEach(function (part) {
      el[id + part] = document.getElementById(id + part);
    });
  });

  // The widest any machine takes, until the attached one says otherwise.
  var WIDEST = { speed: [1, 30], pressure: [1, 33], depth: [0, 10] };
  var limits = WIDEST;
  var chosen = { speed: null, pressure: null, depth: null }; // null: the preset

  var CAP_COLOURS = {
    blue: "#4a90d9", yellow: "#e3c04a", red: "#d95a5a",
    pen: "#888888", custom: "transparent"
  };

  var CLIPPED_NOTE =
    "Part of this design is outside the cutting area and would not be cut.";

  /* The helper says why; whether it "was" or "would" is up to the job. */
  function depthNote(reason, dry) {
    return "Blade depth " + (dry ? "would not be" : "was not") + " set: " +
      reason + ".";
  }

  // -- small helpers -------------------------------------------------------

  function setStatus(message, kind) {
    el.status.textContent = message;
    el.status.className = "status" + (kind ? " " + kind : "");
  }

  function showBanner(message, kind) {
    el.banner.textContent = message;
    el.banner.className = "banner" + (kind ? " " + kind : "");
    el.banner.classList.remove("hidden");
  }

  function hideBanner() {
    el.banner.classList.add("hidden");
  }

  function numberOrNull(input) {
    var raw = input.value.trim();
    if (raw === "") return null;
    var value = parseFloat(raw);
    return isNaN(value) ? null : value;
  }

  function setBusy(state) {
    busy = state;
    el.send.disabled = state;
    el.preview.disabled = state;
    el.refresh.disabled = state;
    el.cancel.classList.toggle("hidden", !state);
    el["progress-track"].classList.toggle("hidden", !state);
    if (!state) el["progress-bar"].style.width = "0";
  }

  // -- tool sliders --------------------------------------------------------

  /*
   * A slider cannot be left empty, so whether it has been set is kept here. A
   * value beyond what this cutter takes is kept too, for the one that does.
   */
  function withinLimits(id, value) {
    return Math.min(Math.max(value, limits[id][0]), limits[id][1]);
  }

  /* What a job asks for: null leaves it to the material preset. */
  function toolValue(id) {
    return chosen[id] === null ? null : withinLimits(id, chosen[id]);
  }

  function drawSlider(id) {
    var preset = currentPreset();
    var fallback = preset && preset[id] !== null ? preset[id] : null;
    var own = toolValue(id);
    var shown = own !== null ? own : fallback;
    // Depth is never taken from the preset: unmoved, the blade is left alone.
    var idle = id === "depth" ? "unchanged" :
      fallback !== null ? "preset · " + fallback : "not set";

    el[id].min = String(limits[id][0]);
    el[id].max = String(limits[id][1]);
    el[id].value = String(shown === null ? limits[id][0] : withinLimits(id, shown));
    el[id + "-min"].textContent = String(limits[id][0]);
    el[id + "-max"].textContent = String(limits[id][1]);
    el[id + "-value"].textContent = own !== null ? String(own) : idle;
    el[id + "-reset"].classList.toggle("hidden", own === null);
    el[id].parentNode.classList.toggle("is-preset", own === null);
  }

  // -- theme ---------------------------------------------------------------

  function applyTheme() {
    var light = host.isLightTheme();
    if (light !== null) document.body.classList.toggle("theme-light", light);
  }

  // -- populate ------------------------------------------------------------

  function fillMedia(presets) {
    mediaPresets = presets;
    el.media.innerHTML = "";
    presets.forEach(function (preset) {
      var option = document.createElement("option");
      option.value = String(preset.code);
      option.textContent = preset.name;
      if (preset.code === 132) option.selected = true;
      el.media.appendChild(option);
    });
    updatePresetReadout();
  }

  function currentPreset() {
    var code = parseInt(el.media.value, 10);
    for (var i = 0; i < mediaPresets.length; i++) {
      if (mediaPresets[i].code === code) return mediaPresets[i];
    }
    return null;
  }

  function updatePresetReadout() {
    SLIDERS.forEach(drawSlider);

    var preset = currentPreset();
    if (!preset) {
      el["preset-summary"].textContent = "—";
      return;
    }

    if (preset.custom) {
      el["preset-summary"].textContent =
        "Set speed, pressure and depth below.";
    } else {
      var bits = [];
      if (preset.pressure !== null) bits.push("pressure " + preset.pressure);
      if (preset.speed !== null) bits.push("speed " + preset.speed);
      if (preset.depth !== null) bits.push("suggested depth " + preset.depth);
      el["preset-summary"].textContent = bits.join(" · ");
    }

    var colour = CAP_COLOURS[preset.cap_color] || "transparent";
    el["cap-swatch"].style.background = colour;
    el["cap-swatch"].style.visibility = colour === "transparent" ? "hidden" : "visible";
  }

  function fillMats(mats) {
    el.mat.innerHTML = "";
    var none = document.createElement("option");
    none.value = "";
    none.textContent = "None / not set";
    el.mat.appendChild(none);

    mats.forEach(function (mat) {
      var option = document.createElement("option");
      option.value = mat;
      option.textContent = mat.replace(/_/g, " ");
      el.mat.appendChild(option);
    });
    writeControl("mat", saved.mat || "");
  }

  function showDevice(info, catalog) {
    el["device-name"].textContent = info.label;
    el["device-dot"].className = "dot" + (info.connected ? " connected" : "");

    if (!info.connected) {
      el["device-name"].textContent = "No cutter found";
      showBanner(
        "No cutter detected. Connect it by USB and switch it on, then press ↻. " +
        "You can still use Dry run to check a design.",
        ""
      );
    } else {
      hideBanner();
    }

    // Media margins shift where a design lands, and differ per model. Saying so
    // up front beats the user discovering it on their material.
    var entry = null;
    for (var i = 0; i < catalog.length; i++) {
      if (catalog[i].name === info.name) { entry = catalog[i]; break; }
    }
    // Speed differs between models, so the sliders' ends follow the machine.
    limits = (entry && entry.tool_limits) || WIDEST;

    if (entry && (entry.margin_left_mm || entry.margin_top_mm)) {
      el["margin-note"].textContent =
        "This model offsets cuts by " + entry.margin_left_mm + "mm across and " +
        entry.margin_top_mm + "mm down, to match its usable media area.";
      el["margin-note"].classList.remove("hidden");
    } else {
      el["margin-note"].classList.add("hidden");
    }

    updatePresetReadout();
  }

  // -- remembered settings -------------------------------------------------

  /*
   * What suits card does not suit vinyl, so these are remembered for each
   * material; the rest belongs to the machine and mat and is remembered once.
   * Bounding box only and Dry run are never remembered: they change what Send
   * does, so they are chosen each time.
   */
  var PER_MATERIAL = ["speed", "pressure", "depth", "passes", "mirror"];
  var SHARED = ["toolholder", "offset-x", "offset-y", "mat", "matless"];
  var UNSET = { speed: "", pressure: "", depth: "", passes: "1", mirror: false };
  var saved = { materials: {} };

  function hasOption(select, value) {
    for (var i = 0; i < select.options.length; i++) {
      if (select.options[i].value === value) return true;
    }
    return false;
  }

  function readControl(id) {
    if (chosen.hasOwnProperty(id)) {
      return chosen[id] === null ? "" : String(chosen[id]);
    }
    return el[id].type === "checkbox" ? el[id].checked : el[id].value;
  }

  function writeControl(id, value) {
    if (chosen.hasOwnProperty(id)) {
      var number = parseInt(value, 10);
      chosen[id] = isNaN(number) ? null : number;
      drawSlider(id);
      return;
    }
    var control = el[id];
    if (control.type === "checkbox") {
      control.checked = !!value;
    } else if (control.tagName !== "SELECT" || hasOption(control, value)) {
      control.value = value;
    }
  }

  function recallMaterial() {
    var mine = saved.materials[el.media.value] || {};
    PER_MATERIAL.forEach(function (id) {
      writeControl(id, mine.hasOwnProperty(id) ? mine[id] : UNSET[id]);
    });
  }

  function recall(settings) {
    saved = settings && typeof settings === "object" ? settings : {};
    if (!saved.materials) saved.materials = {};

    writeControl("media", saved.media);
    recallMaterial();
    SHARED.forEach(function (id) {
      // The mats are not listed yet; fillMats() restores that one.
      if (id !== "mat" && saved.hasOwnProperty(id)) writeControl(id, saved[id]);
    });
    updatePresetReadout();
  }

  function remember() {
    if (mediaPresets.length === 0) return; // nothing to file it under yet

    var mine = {};
    PER_MATERIAL.forEach(function (id) { mine[id] = readControl(id); });
    saved.materials[el.media.value] = mine;
    saved.media = el.media.value;
    SHARED.forEach(function (id) {
      // Until the mats are listed there is no choice to remember.
      if (id !== "mat" || el.mat.options.length > 0) saved[id] = readControl(id);
    });
    host.storage.save(saved);
  }

  // -- geometry ------------------------------------------------------------

  function showWarnings(warnings) {
    if (!warnings || warnings.length === 0) {
      el.warnings.classList.add("hidden");
      return;
    }
    // Built as text, not markup: a message can quote things from the document.
    var list = document.createElement("ul");
    warnings.forEach(function (warning) {
      var item = document.createElement("li");
      var suffix = warning.count > 1 ? " (×" + warning.count + ")" : "";
      item.textContent = warning.message + suffix;
      list.appendChild(item);
    });
    el.warnings.innerHTML = "";
    el.warnings.appendChild(list);
    el.warnings.classList.remove("hidden");
  }

  function extractGeometry() {
    setStatus("Reading artwork from " + host.appName + "…");
    return host.extract().then(function (payload) {
      if (!payload.ok) throw new Error(payload.error || "Could not read the artwork.");
      showWarnings(payload.warnings);
      if (!payload.paths || payload.paths.length === 0) {
        throw new Error(
          "Nothing to cut. Select some paths, or check the artwork is not " +
          "hidden, locked, or a placed image."
        );
      }
      return payload;
    });
  }

  // -- cutting -------------------------------------------------------------

  function buildParams(payload, extra) {
    var params = {
      paths: payload.paths,
      media_width: payload.artboard.width_mm,
      media_height: payload.artboard.height_mm,
      offset_x: numberOrNull(el["offset-x"]) || 0,
      offset_y: numberOrNull(el["offset-y"]) || 0,
      media: parseInt(el.media.value, 10),
      speed: toolValue("speed"),
      pressure: toolValue("pressure"),
      depth: toolValue("depth"),
      toolholder: parseInt(el.toolholder.value, 10),
      cutting_mat: el.mat.value || null,
      passes: parseInt(el.passes.value, 10) || 1,
      matless: el.matless.checked,
      mirror: el.mirror.checked,
      bbox_only: el["bbox-only"].checked,
      dry_run: el["dry-run"].checked
    };

    for (var key in extra) {
      if (extra.hasOwnProperty(key)) params[key] = extra[key];
    }
    return params;
  }

  function onProgress(event) {
    if (event.event !== "progress") return;
    el["progress-bar"].style.width = event.percent + "%";
    setStatus("Cutting… " + event.percent + "%");
  }

  function send() {
    if (busy) return;
    setBusy(true);
    hideBanner();

    extractGeometry()
      .then(function (payload) {
        var params = buildParams(payload, {});
        // Sending the very same job again means "cut what fits".
        var job = JSON.stringify(params);
        params.refuse_clipped = job !== refusedJob;
        refusedJob = null;

        var verb = params.dry_run ? "Simulating" : "Sending";
        setStatus(verb + " " + payload.stats.paths + " paths…");
        return client.call("cut", params, onProgress).catch(function (error) {
          if (error.kind === "clipped") {
            refusedJob = job;
            error.message += " Press Send again to cut only what fits.";
          }
          throw error;
        });
      })
      .then(function (result) {
        if (result.cancelled) {
          setStatus("Cancelled. The cutter was sent home.", "");
          return;
        }
        var where = result.bbox && result.bbox.llx !== undefined
          ? " at " + result.bbox.llx.toFixed(1) + "," + result.bbox.ury.toFixed(1) + "mm"
          : "";
        var dry = el["dry-run"].checked;
        var summary = (dry ? "Simulated " : "Cut ") +
          result.path_count + " paths" + where + ".";
        if (result.clipped_points) {
          summary += " " + (dry ? CLIPPED_NOTE :
            "The part outside the cutting area was left out.");
        }
        if (result.depth_skipped) {
          summary += " " + depthNote(result.depth_skipped, dry);
        }
        setStatus(summary,
          result.clipped_points || result.depth_skipped ? "error" : "ok");
      })
      .catch(function (error) {
        setStatus(error.message, "error");
      })
      .then(function () {
        setBusy(false);
      });
  }

  function preview() {
    if (busy) return;
    setBusy(true);
    hideBanner();

    extractGeometry()
      .then(function (payload) {
        setStatus("Simulating…");
        // Always a dry run: preview must never move the machine.
        var params = buildParams(payload, {
          dry_run: true,
          return_preview: true
        });
        return client.call("cut", params).then(function (result) {
          return { result: result, payload: payload, mirrored: params.mirror };
        });
      })
      .then(function (bundle) {
        el["preview-body"].innerHTML = bundle.result.preview_svg || "";
        var box = bundle.result.bbox || {};
        var size = box.width_mm === undefined ? "" :
          box.width_mm.toFixed(1) + " × " + box.height_mm.toFixed(1) + " mm: ";
        el["preview-meta"].textContent =
          size + bundle.result.preview_paths + " paths, " +
          bundle.payload.stats.points + " points, on " +
          bundle.result.device.replace(/_/g, " ") +
          (bundle.mirrored ? ", mirrored." : ".");
        var notes = [];
        if (bundle.result.clipped_points) notes.push(CLIPPED_NOTE);
        if (bundle.result.depth_skipped) {
          notes.push(depthNote(bundle.result.depth_skipped, true));
        }
        notes.forEach(function (text) {
          var note = document.createElement("div");
          note.className = "preview-warning";
          note.textContent = text;
          el["preview-meta"].appendChild(note);
        });
        el["preview-overlay"].classList.remove("hidden");
        setStatus("Preview ready.", "ok");
      })
      .catch(function (error) {
        setStatus(error.message, "error");
      })
      .then(function () {
        setBusy(false);
      });
  }

  function refreshDevice() {
    setStatus("Looking for a cutter…");
    return client.call("list_devices", {})
      .then(function (info) {
        showDevice(info.attached, info.catalog);
        fillMats(info.cutting_mats);
        setStatus(info.attached.connected ? "Ready" : "Ready (no cutter attached)");
      })
      .catch(function (error) {
        el["device-dot"].className = "dot error";
        el["device-name"].textContent = "Helper error";
        showBanner(error.message, "error");
        setStatus(error.message, "error");
      });
  }

  // -- startup -------------------------------------------------------------

  function start() {
    applyTheme();

    client = host.createClient();

    if (!client.isSupported()) {
      showBanner(host.unsupportedMessage, "error");
      setStatus("Cannot start", "error");
      return;
    }

    setStatus("Starting helper…");
    client.start()
      .then(function () {
        return client.call("ping", {});
      })
      .then(function (info) {
        // A helper that started but cannot reach USB is the most likely
        // misconfiguration, and it must not look like "no cutter plugged in".
        if (!info.driver_available) {
          throw new Error(
            "The helper is running on Python " + info.python + ", which cannot " +
            "reach USB: " + (info.driver_error || "unknown reason") +
            " " + host.usbHint
          );
        }
        return Promise.all([client.call("list_media", {}), host.storage.load()]);
      })
      .then(function (loaded) {
        fillMedia(loaded[0].media);
        recall(loaded[1]);
        return refreshDevice();
      })
      .catch(function (error) {
        showBanner(error.message, "error");
        setStatus("Could not start the helper", "error");
      });

    el.media.addEventListener("change", function () {
      recallMaterial();
      updatePresetReadout();
      remember();
    });
    PER_MATERIAL.concat(SHARED).forEach(function (id) {
      el[id].addEventListener("change", remember);
    });
    SLIDERS.forEach(function (id) {
      el[id].addEventListener("input", function () {
        chosen[id] = parseInt(el[id].value, 10);
        drawSlider(id);
      });
      el[id + "-reset"].addEventListener("click", function () {
        chosen[id] = null;
        drawSlider(id);
        remember();
      });
    });
    el.refresh.addEventListener("click", refreshDevice);
    el.send.addEventListener("click", send);
    el.preview.addEventListener("click", preview);
    el.cancel.addEventListener("click", function () {
      client.call("cancel", {});
      setStatus("Cancelling…");
    });
    el["preview-close"].addEventListener("click", function () {
      el["preview-overlay"].classList.add("hidden");
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" || event.key === "Esc") {
        el["preview-overlay"].classList.add("hidden");
      }
    });

    // Illustrator does not always tear the panel down cleanly, so make sure the
    // helper does not outlive it and hold the USB device open. (In a browser
    // this does nothing: the server notices the tab closing by itself.)
    window.addEventListener("beforeunload", function () {
      if (client) client.stop();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
