// Purpose: Initialize splash, count-up cards, charts, HTMX feedback, and offline registration.
// Depends on: local Chart.js, Bootstrap, HTMX, sessionStorage, and service-worker support.
// Loaded by: frontend/templates/base.html on every page.

// Draw the 48-hour sensor chart with a smooth 800 ms animation and fixed height.
async function drawSensorChart() {
  const canvas = document.getElementById("sensorChart");
  if (!canvas || typeof Chart === "undefined") {
    return;
  }
  const response = await fetch("/api/sensor-chart");
  if (!response.ok) {
    throw new Error("Could not load sensor readings.");
  }
  const points = await response.json();
  new Chart(canvas, {
    type: "line",
    data: {
      labels: points.map((point) => new Date(point.time).toLocaleString()),
      datasets: [
        { label: "Temperature (C)", data: points.map((point) => point.temperature), borderColor: "#1f6f54", backgroundColor: "rgba(31,111,84,0.08)", tension: 0.35, pointRadius: 2, yAxisID: "temperature" },
        { label: "Moisture (%)", data: points.map((point) => point.moisture), borderColor: "#356b9a", backgroundColor: "rgba(53,107,154,0.06)", tension: 0.35, pointRadius: 2, yAxisID: "moisture" }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 800 },
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { position: "top", align: "start" } },
      scales: {
        temperature: { type: "linear", position: "left", title: { display: true, text: "C" }, grid: { color: "#dfe9e3" } },
        moisture: { type: "linear", position: "right", title: { display: true, text: "%" }, grid: { drawOnChartArea: false } },
        x: { grid: { color: "#edf3ef" } }
      }
    }
  });
}

// Animate dashboard counts from zero to their displayed values over 800 ms.
function animateStatCounts() {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    return;
  }
  document.querySelectorAll("[data-count]").forEach((element) => {
    const target = Number(element.dataset.count || 0);
    const started = performance.now();
    function update(now) {
      const progress = Math.min((now - started) / 800, 1);
      element.textContent = String(Math.round(target * progress));
      if (progress < 1) {
        window.requestAnimationFrame(update);
      }
    }
    window.requestAnimationFrame(update);
  });
}

// Reveal cards as they enter the viewport using a throttled scroll check.
function initScrollReveal() {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let scrollCheckPending = false;

  function revealVisibleCards() {
    scrollCheckPending = false;
    const revealLine = window.innerHeight * 0.88;
    document.querySelectorAll(".scroll-reveal:not(.is-visible)").forEach((card) => {
      if (card.getBoundingClientRect().top < revealLine) {
        card.classList.add("is-visible");
      }
    });
  }

  function scheduleScrollCheck() {
    if (scrollCheckPending) {
      return;
    }
    scrollCheckPending = true;
    window.requestAnimationFrame(revealVisibleCards);
  }

  function prepareCards(root) {
    if (!(root instanceof Element) && root !== document) {
      return;
    }
    const cards = [];
    if (root instanceof Element && root.matches("main .card")) {
      cards.push(root);
    }
    cards.push(...root.querySelectorAll("main .card"));
    cards.forEach((card) => card.classList.add("scroll-reveal"));
    if (reducedMotion) {
      cards.forEach((card) => card.classList.add("is-visible"));
      return;
    }
    scheduleScrollCheck();
  }

  prepareCards(document);
  if (!reducedMotion) {
    window.addEventListener("scroll", scheduleScrollCheck, { passive: true });
    window.addEventListener("resize", scheduleScrollCheck);
  }
  document.body.addEventListener("htmx:afterSwap", (event) => prepareCards(event.target));
}

// Close the splash once, honouring sessionStorage and the Skip keyboard control.
function initSplash() {
  const splash = document.getElementById("app-splash");
  if (!splash) {
    return;
  }
  if (sessionStorage.getItem("fwm-splash-shown") === "yes") {
    splash.remove();
    return;
  }
  let closed = false;
  function closeSplash() {
    if (closed) {
      return;
    }
    closed = true;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    splash.classList.add("is-closing");
    window.setTimeout(() => splash.remove(), reduced ? 300 : 400);
    sessionStorage.setItem("fwm-splash-shown", "yes");
  }
  const skip = document.getElementById("app-splash-skip");
  if (skip) {
    skip.addEventListener("click", closeSplash);
  }
  window.setTimeout(closeSplash, 2000);
}

// Show progress at the top of the page during every HTMX request.
function initHtmxProgress() {
  const bar = document.getElementById("htmx-progress");
  if (!bar) {
    return;
  }
  document.body.addEventListener("htmx:beforeRequest", () => bar.classList.add("is-active"));
  document.body.addEventListener("htmx:afterRequest", () => window.setTimeout(() => bar.classList.remove("is-active"), 180));
}

// Hide a toast after five seconds, whether it was in the initial page or added later by HTMX.
function scheduleToastDismiss(toast) {
  if (toast.dataset.dismissScheduled === "yes") {
    return;
  }
  toast.dataset.dismissScheduled = "yes";
  window.setTimeout(() => {
    if (!toast.isConnected) {
      return;
    }
    toast.classList.remove("show");
    window.setTimeout(() => toast.remove(), 300);
  }, 5000);
}

// Find newly added toasts, including fragments placed in inline feedback areas.
function initToastAutoDismiss() {
  document.querySelectorAll(".app-toast").forEach(scheduleToastDismiss);
  const observer = new MutationObserver((mutations) => {
    mutations.forEach((mutation) => {
      mutation.addedNodes.forEach((node) => {
        if (!(node instanceof Element)) {
          return;
        }
        if (node.matches(".app-toast")) {
          scheduleToastDismiss(node);
        }
        node.querySelectorAll(".app-toast").forEach(scheduleToastDismiss);
      });
    });
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

// Surface readable HTMX response errors in the shared Bootstrap toast area.
function showHtmxError(event) {
  const container = document.getElementById("toast-container");
  if (!container) {
    return;
  }
  let message = event.detail.xhr.responseText || "The request could not be completed.";
  try {
    const response = JSON.parse(message);
    message = response.detail || message;
  } catch (error) {
    message = message.trim();
  }
  const toast = document.createElement("div");
  toast.className = "toast app-toast show toast-danger";
  toast.setAttribute("role", "alert");
  const header = document.createElement("div");
  header.className = "toast-header";
  const title = document.createElement("strong");
  title.className = "me-auto";
  title.textContent = "Request failed";
  header.append(title);
  const body = document.createElement("div");
  body.className = "toast-body";
  body.textContent = message;
  toast.append(header, body);
  container.replaceChildren(toast);
  scheduleToastDismiss(toast);
}

// Return to the previous same-site page, otherwise keep the Dashboard fallback link.
function initSmartBack() {
  document.querySelectorAll("[data-smart-back]").forEach((link) => {
    link.addEventListener("click", (event) => {
      if (!document.referrer) {
        return;
      }
      let previousPage;
      try {
        previousPage = new URL(document.referrer);
      } catch (error) {
        return;
      }
      if (previousPage.origin !== window.location.origin || previousPage.href === window.location.href) {
        return;
      }
      event.preventDefault();
      window.history.back();
    });
  });
}

// Enable Bootstrap field feedback while retaining normal form submission.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || !form.classList.contains("needs-validation")) {
    return;
  }
  form.classList.add("was-validated");
  if (!form.checkValidity()) {
    event.preventDefault();
    event.stopPropagation();
  }
}, true);

// Initialize splash and page enhancements after the shared shell has loaded.
document.addEventListener("DOMContentLoaded", () => {
  initSplash();
  initSmartBack();
  initHtmxProgress();
  initToastAutoDismiss();
  initScrollReveal();
  animateStatCounts();
  drawSensorChart().catch((error) => console.error(error));
});

// Listen for server-side HTMX errors and place their detail in a toast.
document.body.addEventListener("htmx:responseError", showHtmxError);

// Register the root-scoped worker for the installable app shell.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch((error) => console.error(error));
}
