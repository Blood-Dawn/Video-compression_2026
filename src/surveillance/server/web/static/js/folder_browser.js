// Server-side folder picker. Loaded after library.js.

// Folder browser modal (R2.3 follow-up)
// A server-side navigator (works in the frozen app + remotely, unlike a native
// OS dialog). Walks directories via /api/library/list_dirs.
window._lbPath = "";
window._lbTargetInputId = "library-folder";
window._lbOnUse = null;

function _showBrowseModal(show) {
  const m = document.getElementById("library-browse-modal");
  if (m) m.style.display = show ? "flex" : "none";
}

async function _lbNavigate(path) {
  const listEl = document.getElementById("lb-dir-list");
  const pathEl = document.getElementById("lb-current-path");
  const hintEl = document.getElementById("lb-hint");
  const useBtn = document.getElementById("lb-use-btn");
  if (listEl) listEl.innerHTML = "Loading...";
  let data;
  try {
    data = await (await fetch("/api/library/list_dirs" + (path ? "?path=" + _enc(path) : ""))).json();
  } catch (e) {
    if (listEl) listEl.textContent = "Could not read that folder.";
    return;
  }
  if (data.error) { if (hintEl) hintEl.textContent = data.error; return; }
  window._lbPath = data.path || "";
  if (pathEl) pathEl.textContent = data.is_root ? "This PC" : (data.path || "/");
  if (useBtn) useBtn.disabled = !!data.is_root;
  if (hintEl) {
    hintEl.textContent = data.is_root ? "Pick a drive, then a folder."
      : ((data.video_count || 0) + " video(s) directly in this folder; subfolders are included too.");
  }
  if (listEl) {
    listEl.innerHTML = "";
    (data.dirs || []).forEach((d) => {
      // A real button: reachable by Tab, opened with Enter or Space, and
      // styled for hover and focus in the stylesheet (.x-dirrow).
      const row = document.createElement("button");
      row.type = "button";
      row.className = "x-dirrow";
      row.textContent = (data.is_root ? "" : "[dir] ") + d.name;
      row.addEventListener("click", () => _lbNavigate(d.path));
      listEl.appendChild(row);
    });
    if (!(data.dirs || []).length) {
      listEl.innerHTML = '<div style="padding:6px;color:var(--text-dim);">No subfolders here. Use this folder, or go Up.</div>';
    }
  }
}

async function browseFolderInto(inputId, onUse) {
  // Lands the chosen path in whatever <input> the caller names and,
  // optionally, runs a callback afterward (Setup's folder fields use it
  // without triggering a Library reload). Tries the host's NATIVE folder
  // picker first and falls back to the in-app server-side browser when the
  // server reports no dialog could be shown or cannot be reached.
  let data = null;
  try {
    data = await (await fetch("/api/library/browse_folder")).json();
  } catch (e) {
    data = { error: "unreachable" };
  }
  // The server says when no native dialog could be shown (remote client,
  // headless host, frozen build): use the in-app browser then, too.
  if (!data || data.error) {
    window._lbTargetInputId = inputId;
    window._lbOnUse = onUse || null;
    _showBrowseModal(true);
    const el = document.getElementById(inputId);
    const start = (el && el.value.trim()) || "";
    await _lbNavigate(start);
    return;
  }
  // An empty path with no error means the user cancelled: do nothing.
  if (!data.path) return;
  const el = document.getElementById(inputId);
  if (el) {
    el.value = data.path;
    // Fields like setup-output-dir keep another field in sync via an
    // 'input' listener; a value set from JS doesn't fire that on its
    // own, so dispatch one explicitly.
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
  if (typeof onUse === "function") onUse(data.path);
}
window.browseFolderInto = browseFolderInto;

async function browseLibraryFolder() {
  await browseFolderInto("library-folder", () => loadLibrary());
}
window.browseLibraryFolder = browseLibraryFolder;

async function lbUp() {
  let data;
  try {
    data = await (await fetch("/api/library/list_dirs" + (window._lbPath ? "?path=" + _enc(window._lbPath) : ""))).json();
  } catch (e) { return; }
  // parent is "" -> drive list; null -> already at top.
  if (data.parent === null || data.parent === undefined) { await _lbNavigate(""); return; }
  await _lbNavigate(data.parent);
}
window.lbUp = lbUp;

function lbUseFolder() {
  if (!window._lbPath) return;
  const inputId = window._lbTargetInputId || "library-folder";
  const folderEl = document.getElementById(inputId);
  if (folderEl) {
    folderEl.value = window._lbPath;
    folderEl.dispatchEvent(new Event("input", { bubbles: true }));
  }
  const onUse = window._lbOnUse;
  const path = window._lbPath;
  window._lbTargetInputId = "library-folder";
  window._lbOnUse = null;
  closeBrowseModal();
  if (typeof onUse === "function") onUse(path);
}
window.lbUseFolder = lbUseFolder;

function closeBrowseModal() { _showBrowseModal(false); }
window.closeBrowseModal = closeBrowseModal;
