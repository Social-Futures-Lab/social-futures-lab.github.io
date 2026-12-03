(function () {
  "use strict";

  var params = new URLSearchParams(window.location.search);
  if (!params.has("edit") && !params.has("login")) {
    return;
  }

  var ROUTES = {
    "": "index.html",
    "index": "index.html",
    "index.html": "index.html",
    "research": "research.html",
    "research.html": "research.html",
    "members": "members.html",
    "members.html": "members.html",
    "news": "news.html",
    "news.html": "news.html",
    "resources": "resources.html",
    "resources.html": "resources.html",
    "pub_details": "pub_details.html",
    "pub_details.html": "pub_details.html"
  };

  var seg = window.location.pathname.split("/").pop() || "";
  var templateFile = ROUTES[seg];
  if (!templateFile) {
    return;
  }

  function ensureStylesheet(href) {
    var existing = document.querySelectorAll('link[rel="stylesheet"]');
    for (var i = 0; i < existing.length; i++) {
      if ((existing[i].getAttribute("href") || "").indexOf("mavo.min.css") !== -1) {
        return;
      }
    }
    var link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    document.head.appendChild(link);
  }

  function mountTemplateAndBootMavo(templateHtml) {
    document.documentElement.classList.remove("js-pub-filter");
    ensureStylesheet("css/mavo.min.css");

    var parser = new DOMParser();
    var doc = parser.parseFromString(templateHtml, "text/html");
    var tplScripts = doc.body.querySelectorAll("script");
    for (var i = 0; i < tplScripts.length; i++) {
      tplScripts[i].remove();
    }

    var editableApps = doc.body.querySelectorAll("[mv-storage]");
    for (var m = 0; m < editableApps.length; m++) {
      var appEl = editableApps[m];
      var barAttr = appEl.getAttribute("mv-bar") || "";
      if (barAttr === "no-login") {
        appEl.removeAttribute("mv-bar");
      }
      if (params.has("edit")) {
        if (!appEl.hasAttribute("mv-permissions")) {
          appEl.setAttribute("mv-permissions", "read login edit add delete");
        }
        appEl.setAttribute("mv-mode", "edit");
      }
    }

    // Remove non-script children from current document.body, keeping loaded scripts intact.
    var currentChildren = Array.prototype.slice.call(document.body.childNodes);
    var firstScript = null;
    for (var j = 0; j < currentChildren.length; j++) {
      var node = currentChildren[j];
      if (node.nodeType === 1 && node.tagName.toLowerCase() === "script") {
        if (!firstScript) {
          firstScript = node;
        }
      } else {
        document.body.removeChild(node);
      }
    }

    var newNodes = Array.prototype.slice.call(doc.body.childNodes);
    for (var k = 0; k < newNodes.length; k++) {
      document.body.insertBefore(document.importNode(newNodes[k], true), firstScript);
    }

    if (!window.Mavo) {
      var script = document.createElement("script");
      script.src = "js/mavo.es5.min.js";
      document.head.appendChild(script);
    } else if (typeof window.Mavo.init === "function") {
      window.Mavo.init();
    }
  }

  function start() {
    fetch("templates/" + templateFile, { credentials: "same-origin" })
      .then(function (resp) {
        if (!resp.ok) {
          throw new Error("Failed to load template: " + resp.status);
        }
        return resp.text();
      })
      .then(mountTemplateAndBootMavo)
      .catch(function (err) {
        console.error("[SFL edit-loader]", err);
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
