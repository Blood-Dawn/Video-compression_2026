// Phone uploads on the desktop dashboard.
//
//  * libraryShowPhoneUploads(): the Library's "Phone uploads" button. Opens the
//    folder paired phones upload into, in one click.
//  * A pop-up ("New clip from <phone>") whenever a paired phone finishes an
//    upload, with a button that jumps to it in the Library. Polls
//    /api/upload/arrivals every few seconds; the first poll only learns the
//    current position, so opening the dashboard never replays old clips.
//
// Author: Bloodawn (KheivenD), 2026-12-09.
(function () {
  "use strict";

  async function libraryShowPhoneUploads() {
    try {
      const data = await (await fetch("/api/upload/folder")).json();
      const el = document.getElementById("library-folder");
      if (el && data.folder) el.value = data.folder;
      if (typeof switchTab === "function") switchTab("library");
      if (typeof loadLibrary === "function") await loadLibrary();
    } catch (e) { /* the Load button still works */ }
  }
  window.libraryShowPhoneUploads = libraryShowPhoneUploads;

  function stack() {
    let s = document.getElementById("phone-toasts");
    if (!s) {
      s = document.createElement("div");
      s.id = "phone-toasts";
      s.setAttribute("role", "status");
      s.setAttribute("aria-live", "polite");
      document.body.appendChild(s);
    }
    return s;
  }

  function showArrival(a) {
    const t = document.createElement("div");
    t.className = "phone-toast";
    const title = document.createElement("div");
    title.className = "phone-toast-title";
    title.textContent = "New clip from " + a.device;
    const name = document.createElement("div");
    name.className = "phone-toast-name";
    name.textContent = a.name;
    const row = document.createElement("div");
    row.className = "phone-toast-row";
    const show = document.createElement("button");
    show.type = "button";
    show.className = "btn btn-primary";
    show.textContent = "Show in Library";
    show.onclick = () => { t.remove(); libraryShowPhoneUploads(); };
    const close = document.createElement("button");
    close.type = "button";
    close.className = "btn btn-ghost";
    close.textContent = "Dismiss";
    close.onclick = () => t.remove();
    row.appendChild(show);
    row.appendChild(close);
    t.appendChild(title);
    t.appendChild(name);
    t.appendChild(row);
    stack().appendChild(t);
    setTimeout(() => t.remove(), 20000);
  }
  window._phoneShowArrival = showArrival;

  let since = -1;
  async function poll() {
    try {
      const res = await fetch("/api/upload/arrivals?since=" + since);
      if (!res.ok) return;
      const data = await res.json();
      if (since >= 0) (data.items || []).forEach(showArrival);
      since = data.latest;
    } catch (e) { /* offline: try again next tick */ }
  }
  poll();
  setInterval(poll, 4000);
})();
