// Click-to-load map: nothing is requested from the map provider until the visitor asks.
// The button is hidden in the HTML and shown here, so it never appears without JavaScript.
(() => {
  "use strict";
  document.querySelectorAll("[data-map-embed]").forEach((button) => {
    button.hidden = false;
    button.addEventListener("click", () => {
      const container = button.closest("[data-map]");
      const iframe = document.createElement("iframe");
      iframe.src = button.dataset.mapEmbed;
      iframe.title = button.dataset.mapTitle || "";
      iframe.className = "map__frame";
      iframe.referrerPolicy = "no-referrer";
      iframe.setAttribute("sandbox", "allow-scripts allow-same-origin allow-popups");
      container.replaceChildren(iframe);
      iframe.focus();
    });
  });
})();
