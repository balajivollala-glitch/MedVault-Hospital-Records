(() => {
  "use strict";

  const IMAGE_EXTENSIONS = new Set(["png", "jpg", "jpeg", "webp"]);

  const state = {
    documents: [],
    activeTypeFilter: "all",
    pendingDeleteId: null,
    activePreviewDoc: null,
    onDeleteCallback: null,
  };

  /* Shared Utilities */
  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / (1024 * 1024)).toFixed(2)} MB`;
  }

  function formatNumber(num) {
    return (Number(num) || 0).toLocaleString();
  }

  function formatDate(isoString) {
    if (!isoString) return "—";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return isoString;
    return date.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function showToast(message, variant = "primary") {
    const toastContainer = document.getElementById("toastContainer");
    if (!toastContainer) return;

    const toastEl = document.createElement("div");
    toastEl.className = `toast align-items-center text-bg-${variant} border-0`;
    toastEl.setAttribute("role", "status");
    toastEl.setAttribute("aria-live", "polite");

    const wrapper = document.createElement("div");
    wrapper.className = "d-flex";

    const body = document.createElement("div");
    body.className = "toast-body";
    body.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn-close btn-close-white me-2 m-auto";
    closeBtn.setAttribute("data-bs-dismiss", "toast");
    closeBtn.setAttribute("aria-label", "Close");

    wrapper.append(body, closeBtn);
    toastEl.appendChild(wrapper);
    toastContainer.appendChild(toastEl);

    const instance = new bootstrap.Toast(toastEl, { delay: 3500 });
    toastEl.addEventListener("hidden.bs.toast", () => toastEl.remove());
    instance.show();
  }

  function csrfToken() {
    return document.querySelector('meta[name="csrf-token"]')?.content || "";
  }

  async function apiRequest(url, options = {}) {
    const headers = new Headers(options.headers || {});
    if (!["GET", "HEAD", "OPTIONS"].includes(String(options.method || "GET").toUpperCase())) {
      headers.set("X-CSRF-Token", csrfToken());
    }
    const response = await fetch(url, { ...options, headers });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || `Request failed (${response.status})`);
    }
    return data;
  }

  function updateSidebarCount(count) {
    const pill = document.getElementById("sidebarDocCount");
    if (pill) {
      pill.textContent = formatNumber(count);
    }
  }

  function statusBadge(status) {
    if (status === "indexed") {
      return '<span class="badge text-bg-success-subtle text-success border border-success-subtle">Indexed</span>';
    }
    return '<span class="badge text-bg-warning-subtle text-warning-emphasis border border-warning-subtle">No Text</span>';
  }

  function assetTypeLabel(assetType) {
    if (assetType === "reference_image") return "Reference Image";
    if (assetType === "embedded_image") return "Embedded Figure";
    return "Page Snapshot";
  }

  /* Shared Sidebar & Modals */
  let previewModal = null;
  let visualModal = null;
  let deleteModal = null;

  function setupThemeAndSidebar() {
    const themeBtn = document.getElementById("themeToggleBtn");
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const applyTheme = (preference) => {
      const dark = preference === "dark" || (preference === "auto" && media.matches);
      document.documentElement.dataset.bsTheme = dark ? "dark" : "light";
      document.documentElement.dataset.themePreference = preference;
      if (themeBtn) {
        const icon = themeBtn.querySelector("i");
        if (icon) icon.className = preference === "dark" ? "bi bi-moon-stars-fill" : preference === "light" ? "bi bi-sun-fill" : "bi bi-circle-half";
        themeBtn.title = `Theme: ${preference[0].toUpperCase()}${preference.slice(1)} (click to change)`;
        themeBtn.setAttribute("aria-label", themeBtn.title);
      }
    };
    let preference = "auto";
    try { preference = localStorage.getItem("docuSearchTheme") || "auto"; } catch (_err) {}
    if (!["auto", "light", "dark"].includes(preference)) preference = "auto";
    applyTheme(preference);
    media.addEventListener?.("change", () => { if (preference === "auto") applyTheme(preference); });
    themeBtn?.addEventListener("click", () => {
      preference = preference === "auto" ? "dark" : preference === "dark" ? "light" : "auto";
      try { localStorage.setItem("docuSearchTheme", preference); } catch (_err) {}
      applyTheme(preference);
      showToast(`Theme set to ${preference}.`, "primary");
    });

    const collapseBtn = document.getElementById("sidebarCollapseBtn");
    const syncCollapseBtn = () => {
      const collapsed = document.documentElement.classList.contains("sidebar-collapsed");
      collapseBtn?.setAttribute("aria-expanded", String(!collapsed));
      collapseBtn?.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
      if (collapseBtn) collapseBtn.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
    };
    syncCollapseBtn();
    collapseBtn?.addEventListener("click", () => {
      const collapsed = document.documentElement.classList.toggle("sidebar-collapsed");
      try { localStorage.setItem("docuSearchSidebar", collapsed ? "collapsed" : "expanded"); } catch (_err) {}
      syncCollapseBtn();
    });

    document.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        const target = document.getElementById("searchQueryInput") || document.getElementById("headerQuickSearchInput");
        if (target) { event.preventDefault(); target.focus(); target.select?.(); }
      }
    });
  }

  function fileTypeIcon(fileType) {
    const type = String(fileType || "").toLowerCase();
    const wrap = document.createElement("span");
    wrap.className = `file-type-icon${type === "pdf" ? " is-pdf" : IMAGE_EXTENSIONS.has(type) ? " is-image" : type === "txt" ? " is-txt" : ""}`;
    const icon = document.createElement("i");
    icon.className = type === "pdf" ? "bi bi-file-earmark-pdf" : IMAGE_EXTENSIONS.has(type) ? "bi bi-file-earmark-image" : "bi bi-file-earmark-text";
    wrap.appendChild(icon);
    return wrap;
  }

  function setupSharedShell() {
    setupThemeAndSidebar();
    const sidebar = document.getElementById("appSidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    const mobileMenuBtn = document.getElementById("mobileMenuBtn");

    if (mobileMenuBtn && sidebar && backdrop) {
      const toggle = (open) => {
        sidebar.classList.toggle("open", open);
        backdrop.classList.toggle("show", open);
      };
      mobileMenuBtn.addEventListener("click", () => {
        toggle(!sidebar.classList.contains("open"));
      });
      backdrop.addEventListener("click", () => toggle(false));
    }

    const previewEl = document.getElementById("documentPreviewModal");
    if (previewEl) {
      previewModal = new bootstrap.Modal(previewEl);
      const copyBtn = document.getElementById("copyExtractedTextBtn");
      copyBtn?.addEventListener("click", async () => {
        const text = state.activePreviewDoc?.extracted_text || "";
        if (!text) {
          showToast("No extracted text available to copy.", "warning");
          return;
        }
        try {
          await navigator.clipboard.writeText(text);
          showToast("Extracted text copied to clipboard.", "success");
        } catch (_err) {
          showToast("Clipboard permission unavailable in this browser context.", "warning");
        }
      });
    }

    const visualEl = document.getElementById("visualInspectorModal");
    if (visualEl) {
      visualModal = new bootstrap.Modal(visualEl);
    }

    const deleteEl = document.getElementById("deleteConfirmModal");
    if (deleteEl) {
      deleteModal = new bootstrap.Modal(deleteEl);
      const confirmBtn = document.getElementById("confirmDeleteBtn");
      confirmBtn?.addEventListener("click", async () => {
        if (!state.pendingDeleteId) return;
        const targetId = state.pendingDeleteId;
        confirmBtn.disabled = true;
        try {
          const res = await apiRequest(`/api/documents/${encodeURIComponent(targetId)}`, {
            method: "DELETE",
          });
          deleteModal.hide();
          showToast(res.message || "Document deleted.", "success");
          if (typeof state.onDeleteCallback === "function") {
            await state.onDeleteCallback(targetId);
          }
        } catch (err) {
          showToast(err.message, "danger");
        } finally {
          confirmBtn.disabled = false;
          state.pendingDeleteId = null;
        }
      });
    }
  }

  function openVisualLightbox(asset, docFilename) {
    if (!visualModal) return;
    document.getElementById("visualModalTitle").textContent =
      docFilename || "Reference Visual";
    document.getElementById("visualModalMeta").textContent =
      `${assetTypeLabel(asset.asset_type)} · Page ${asset.page_number} · ${asset.width}×${asset.height}px`;
    const imgEl = document.getElementById("visualModalImg");
    imgEl.src = asset.url;
    imgEl.alt = asset.caption || docFilename || "Reference visual";
    document.getElementById("visualModalCaption").textContent = asset.caption || "";
    document.getElementById("visualModalOpenRawBtn").href = asset.url;
    visualModal.show();
  }

  function createAssetThumbCard(asset, docFilename) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "visual-thumb-card";
    btn.title = asset.caption || "Click to inspect full image";

    const frame = document.createElement("div");
    frame.className = "visual-thumb-frame";
    const img = document.createElement("img");
    img.src = asset.url;
    img.loading = "lazy";
    img.alt = asset.caption || `${docFilename} page ${asset.page_number}`;
    frame.appendChild(img);

    const caption = document.createElement("div");
    caption.className = "visual-thumb-caption";
    caption.textContent = asset.caption || `${assetTypeLabel(asset.asset_type)} · P.${asset.page_number}`;

    btn.append(frame, caption);
    btn.addEventListener("click", () => openVisualLightbox(asset, docFilename));
    return btn;
  }

  async function openDocumentPreview(docId) {
    if (!previewModal) return;
    try {
      const data = await apiRequest(`/api/documents/${encodeURIComponent(docId)}`);
      const doc = data.document;
      state.activePreviewDoc = doc;

      document.getElementById("previewModalTitle").textContent = doc.filename;
      document.getElementById("previewModalMeta").textContent =
        `${doc.file_type.toUpperCase()} · ${formatBytes(doc.file_size)} · ${formatNumber(doc.page_count)} page(s) · ${formatNumber(doc.word_count)} words`;

      const assetsSection = document.getElementById("previewModalAssetsSection");
      const assetsGrid = document.getElementById("previewModalAssetsGrid");
      assetsGrid.innerHTML = "";

      const assets = doc.assets || [];
      if (assets.length > 0) {
        assets.forEach((asset) => {
          assetsGrid.appendChild(createAssetThumbCard(asset, doc.filename));
        });
        assetsSection.classList.remove("d-none");
      } else {
        assetsSection.classList.add("d-none");
      }

      document.getElementById("previewModalText").textContent =
        doc.extracted_text || "(No extractable text was found in this document.)";
      document.getElementById("modalDownloadBtn").href =
        `/documents/${encodeURIComponent(doc.document_id)}/download`;
      previewModal.show();
    } catch (err) {
      showToast(err.message, "danger");
    }
  }

  function promptDeleteDocument(doc, onDeleted) {
    if (!deleteModal) return;
    state.pendingDeleteId = doc.document_id;
    state.onDeleteCallback = onDeleted;
    document.getElementById("deleteDocName").textContent = doc.filename;
    deleteModal.show();
  }

  function renderKpiCards(stats) {
    const map = {
      statTotalDocs: formatNumber(stats.total_documents),
      statTotalVisuals: formatNumber(stats.total_visual_assets || 0),
      statTotalWords: formatNumber(stats.total_words),
      statTotalPages: formatNumber(stats.total_pages),
      statTotalBytes: formatBytes(stats.total_bytes),
      statTotalPatients: formatNumber(stats.total_patients || 0),
      statPendingReview: formatNumber(stats.pending_review || 0),
      statVerifiedDocuments: formatNumber(stats.verified_documents || 0),
      statDocumentsToday: formatNumber(stats.documents_today || 0),
    };
    Object.entries(map).forEach(([id, val]) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    });
    updateSidebarCount(stats.total_documents);
  }

  /* Page 1: Overview */
  async function initOverviewPage() {
    const root = document.getElementById("overviewPageRoot");
    if (!root) return;

    const recentList = document.getElementById("recentDocumentsList");
    try {
      const [stats, docsPayload] = await Promise.all([
        apiRequest("/api/stats"),
        apiRequest("/api/documents?limit=5"),
      ]);
      renderKpiCards(stats);

      const docs = docsPayload.documents || [];
      recentList.innerHTML = "";
      if (!docs.length) {
        recentList.innerHTML = `
          <div class="p-4 text-center text-secondary small">
            No repository artifacts yet. Open <strong>Ingestion &amp; Upload</strong> to add a PDF, TXT, or reference image.
          </div>
        `;
        return;
      }

      docs.forEach((doc) => {
        const item = document.createElement("div");
        item.className = "list-group-item d-flex justify-content-between align-items-center gap-3 px-4 py-3";

        const left = document.createElement("div");
        left.className = "d-flex align-items-center gap-3 min-w-0";
        const leftText = document.createElement("div");
        leftText.className = "min-w-0";
        const titleBtn = document.createElement("button");
        titleBtn.type = "button";
        titleBtn.className = "doc-title-btn text-truncate d-block";
        titleBtn.textContent = doc.filename;
        titleBtn.addEventListener("click", () => openDocumentPreview(doc.document_id));

        const sub = document.createElement("div");
        sub.className = "small text-secondary";
        sub.textContent = `${doc.file_type.toUpperCase()} · ${formatBytes(doc.file_size)} · ${formatNumber(doc.word_count)} words · ${formatNumber(doc.asset_count || 0)} visual(s)`;
        leftText.append(titleBtn, sub);
        left.append(fileTypeIcon(doc.file_type), leftText);

        const actions = document.createElement("div");
        actions.className = "d-flex gap-2 flex-shrink-0";

        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "btn btn-outline-primary btn-sm";
        viewBtn.innerHTML = '<i class="bi bi-eye"></i>';
        viewBtn.title = "Inspect document & visuals";
        viewBtn.addEventListener("click", () => openDocumentPreview(doc.document_id));

        const dlLink = document.createElement("a");
        dlLink.href = `/documents/${encodeURIComponent(doc.document_id)}/download`;
        dlLink.className = "btn btn-outline-secondary btn-sm";
        dlLink.innerHTML = '<i class="bi bi-download"></i>';
        dlLink.title = "Download original";

        actions.append(viewBtn, dlLink);
        item.append(left, actions);
        recentList.appendChild(item);
      });
    } catch (err) {
      showToast(`Failed to load overview: ${err.message}`, "danger");
    }
  }

  /* Page 2: Ingestion & Upload */
  function initUploadPage() {
    const root = document.getElementById("uploadPageRoot");
    if (!root) return;

    const form = document.getElementById("uploadForm");
    const dropzone = document.getElementById("uploadDropzone");
    const fileInput = document.getElementById("documentFileInput");
    const browseBtn = document.getElementById("browseFileBtn");
    const selectedBox = document.getElementById("selectedFileBox");
    const selectedName = document.getElementById("selectedFileName");
    const selectedSize = document.getElementById("selectedFileSize");
    const clearBtn = document.getElementById("clearSelectedFileBtn");
    const referenceTextInput = document.getElementById("referenceTextInput");
    const patientSelect = document.getElementById("patientSelect");
    if (patientSelect) {
      apiRequest("/api/patients?limit=500").then((data) => {
        (data.patients || []).forEach((patient) => {
          const option = document.createElement("option");
          option.value = patient.patient_id;
          option.textContent = `${patient.full_name} · ${patient.mrn}`;
          patientSelect.appendChild(option);
        });
      }).catch(() => {});
    }
    const referenceTextCount = document.getElementById("referenceTextCount");
    const selectedPreview = document.getElementById("selectedFilePreview");
    const selectedIcon = document.getElementById("selectedFileIcon");
    const progressWrap = document.getElementById("uploadProgressWrap");
    const progressBar = document.getElementById("uploadProgressBar");
    const progressBarWrap = document.getElementById("uploadProgressBarWrap");
    const progressLabel = document.getElementById("uploadProgressLabel");
    const progressPercent = document.getElementById("uploadProgressPercent");
    const maxUploadBytes = 10 * 1024 * 1024;
    const allowedUploadExtensions = new Set(["pdf", "txt", "png", "jpg", "jpeg", "webp"]);
    let previewObjectUrl = null;
    const feedback = document.getElementById("uploadFeedback");
    const submitBtn = document.getElementById("uploadSubmitBtn");

    const resultCard = document.getElementById("uploadResultCard");
    const resultSubtitle = document.getElementById("uploadResultSubtitle");
    const resultMetrics = document.getElementById("uploadResultMetrics");
    const resultViewBtn = document.getElementById("uploadResultViewBtn");
    const resultDownloadLink = document.getElementById("uploadResultDownloadLink");

    function setFeedback(message, type = "info") {
      if (!message) {
        feedback.className = "alert d-none mt-3 mb-0";
        feedback.textContent = "";
        return;
      }
      feedback.className = `alert alert-${type} mt-3 mb-0 py-2 small`;
      feedback.textContent = message;
    }

    function setUploadProgress(percent, label) {
      const value = Math.max(0, Math.min(100, Math.round(percent)));
      progressWrap?.classList.remove("d-none");
      if (progressBar) progressBar.style.width = `${value}%`;
      progressBarWrap?.setAttribute("aria-valuenow", String(value));
      if (progressPercent) progressPercent.textContent = `${value}%`;
      if (progressLabel && label) progressLabel.textContent = label;
    }

    function updateFile(file) {
      setFeedback("");
      progressWrap?.classList.add("d-none");
      if (previewObjectUrl) { URL.revokeObjectURL(previewObjectUrl); previewObjectUrl = null; }
      if (!file) {
        fileInput.value = "";
        selectedBox.classList.add("d-none");
        selectedPreview?.classList.add("d-none");
        selectedIcon?.classList.remove("d-none");
        submitBtn.disabled = true;
        return;
      }
      const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
      if (!allowedUploadExtensions.has(ext)) {
        setFeedback(`Unsupported file type .${ext || "unknown"}. Choose PDF, TXT, PNG, JPG, JPEG, or WEBP.`, "danger");
        fileInput.value = "";
        selectedBox.classList.add("d-none");
        submitBtn.disabled = true;
        return;
      }
      if (file.size > maxUploadBytes) {
        setFeedback(`This file is ${formatBytes(file.size)}. The upload limit is 10 MB.`, "danger");
        fileInput.value = "";
        selectedBox.classList.add("d-none");
        submitBtn.disabled = true;
        return;
      }
      selectedName.textContent = file.name;
      selectedSize.textContent = `${formatBytes(file.size)} · ${ext.toUpperCase()} · ready to index`;
      if (selectedPreview && file.type.startsWith("image/")) {
        previewObjectUrl = URL.createObjectURL(file);
        selectedPreview.src = previewObjectUrl;
        selectedPreview.classList.remove("d-none");
        selectedIcon?.classList.add("d-none");
      } else {
        selectedPreview?.classList.add("d-none");
        selectedIcon?.classList.remove("d-none");
      }
      selectedBox.classList.remove("d-none");
      submitBtn.disabled = false;
    }

    referenceTextInput?.addEventListener("input", () => {
      if (referenceTextCount) referenceTextCount.textContent = `${referenceTextInput.value.length} / 2000`;
    });

    function setLoading(isLoading) {
      submitBtn.disabled = isLoading || !fileInput.files.length;
      submitBtn.querySelector(".btn-label").classList.toggle("d-none", isLoading);
      submitBtn.querySelector(".btn-spinner").classList.toggle("d-none", !isLoading);
    }

    browseBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      fileInput.click();
    });

    dropzone.addEventListener("click", () => fileInput.click());
    dropzone.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        fileInput.click();
      }
    });

    fileInput.addEventListener("change", () => updateFile(fileInput.files[0] || null));
    clearBtn.addEventListener("click", () => updateFile(null));

    ["dragenter", "dragover"].forEach((evt) => {
      dropzone.addEventListener(evt, (event) => {
        event.preventDefault();
        dropzone.classList.add("drag-over");
      });
    });

    ["dragleave", "drop"].forEach((evt) => {
      dropzone.addEventListener(evt, (event) => {
        event.preventDefault();
        dropzone.classList.remove("drag-over");
      });
    });

    dropzone.addEventListener("drop", (event) => {
      const files = event.dataTransfer?.files;
      if (files && files.length > 0) {
        const transfer = new DataTransfer();
        transfer.items.add(files[0]);
        fileInput.files = transfer.files;
        updateFile(files[0]);
      }
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const file = fileInput.files[0];
      if (!file) {
        setFeedback("Please select a file before uploading.", "warning");
        return;
      }

      const formData = new FormData();
      formData.append("file", file);
      formData.append("reference_text", referenceTextInput.value.trim());
      ["patientSelect", "categorySelect", "departmentSelect", "encounterTypeSelect", "documentDateInput"].forEach((id) => {
        const el = document.getElementById(id);
        if (el?.name) formData.append(el.name, el.value);
      });

      setLoading(true);
      setFeedback("");
      setUploadProgress(0, "Uploading file…");
      try {
        const res = await new Promise((resolve, reject) => {
          const xhr = new XMLHttpRequest();
          xhr.open("POST", "/api/documents/upload");
          xhr.setRequestHeader("X-CSRF-Token", csrfToken());
          xhr.responseType = "json";
          xhr.upload.addEventListener("progress", (event) => {
            if (event.lengthComputable) {
              const pct = (event.loaded / event.total) * 100;
              setUploadProgress(pct, pct >= 100 ? "Upload complete — extracting text and visuals…" : "Uploading file…");
            }
          });
          xhr.addEventListener("load", () => {
            const data = xhr.response || {};
            if (xhr.status >= 200 && xhr.status < 300) resolve(data);
            else reject(new Error(data.error || `Request failed (${xhr.status})`));
          });
          xhr.addEventListener("error", () => reject(new Error("Network error during upload.")));
          xhr.send(formData);
        });
        setUploadProgress(100, "Indexed successfully.");
        const doc = res.document;
        setFeedback(res.message, "success");
        showToast("Artifact indexed successfully.", "success");
        updateFile(null);
        referenceTextInput.value = "";
        if (referenceTextCount) referenceTextCount.textContent = "0 / 2000";
        progressWrap?.classList.remove("d-none");

        const stats = await apiRequest("/api/stats");
        updateSidebarCount(stats.total_documents);

        resultSubtitle.textContent = `${doc.filename} · ID: ${doc.document_id}`;
        resultMetrics.innerHTML = `
          <div class="col-6 col-sm-3"><div class="text-secondary">Type</div><div class="fw-semibold text-uppercase">${doc.file_type}</div></div>
          <div class="col-6 col-sm-3"><div class="text-secondary">Size</div><div class="fw-semibold">${formatBytes(doc.file_size)}</div></div>
          <div class="col-6 col-sm-3"><div class="text-secondary">Words</div><div class="fw-semibold">${formatNumber(doc.word_count)}</div></div>
          <div class="col-6 col-sm-3"><div class="text-secondary">Visual Assets</div><div class="fw-semibold">${formatNumber(doc.asset_count || 0)}</div></div>
        `;
        resultViewBtn.onclick = () => openDocumentPreview(doc.document_id);
        resultDownloadLink.href = `/documents/${encodeURIComponent(doc.document_id)}/download`;
        resultCard.classList.remove("d-none");
      } catch (err) {
        setFeedback(err.message, "danger");
        showToast(err.message, "danger");
      } finally {
        setLoading(false);
      }
    });
  }

  /* Page 3: Text & Visual Search */
  function createHighlightedTextFragment(text, keywords) {
    const fragment = document.createDocumentFragment();
    if (!text || !keywords.length) {
      fragment.appendChild(document.createTextNode(text || ""));
      return fragment;
    }

    const escaped = keywords.map((kw) => kw.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const regex = new RegExp(`(${escaped.join("|")})`, "gi");
    const parts = text.split(regex);

    parts.forEach((part) => {
      if (!part) return;
      const isMatch = keywords.some((kw) => part.toLowerCase() === kw.toLowerCase());
      if (isMatch) {
        const mark = document.createElement("mark");
        mark.className = "keyword-highlight";
        mark.textContent = part;
        fragment.appendChild(mark);
      } else {
        fragment.appendChild(document.createTextNode(part));
      }
    });
    return fragment;
  }

  function initSearchPage() {
    const root = document.getElementById("searchPageRoot");
    if (!root) return;

    const form = document.getElementById("searchForm");
    const queryInput = document.getElementById("searchQueryInput");
    const modeSelect = document.getElementById("searchModeSelect");
    const visualOnlySwitch = document.getElementById("visualOnlySwitch");
    const clearBtn = document.getElementById("clearSearchBtn");
    const metaBar = document.getElementById("searchMetaBar");
    const resultsContainer = document.getElementById("searchResultsContainer");
    const recentWrap = document.getElementById("recentSearchesWrap");
    const recentList = document.getElementById("recentSearchesList");
    const clearRecentBtn = document.getElementById("clearRecentSearchesBtn");
    const recentKey = "docuSearchRecentSearches";
    const readRecent = () => { try { return JSON.parse(localStorage.getItem(recentKey) || "[]"); } catch (_err) { return []; } };
    const renderRecent = () => {
      const recent = readRecent().filter(Boolean).slice(0, 6);
      if (!recentWrap || !recentList) return;
      recentWrap.classList.toggle("d-none", recent.length === 0);
      recentList.innerHTML = "";
      recent.forEach((term) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "btn btn-outline-secondary btn-sm recent-search-chip";
        chip.textContent = term;
        chip.addEventListener("click", () => { queryInput.value = term; runSearch(term, modeSelect.value, visualOnlySwitch.checked); });
        recentList.appendChild(chip);
      });
    };
    const rememberSearch = (term) => {
      const clean = term.trim();
      if (!clean) return;
      const next = [clean, ...readRecent().filter((item) => item.toLowerCase() !== clean.toLowerCase())].slice(0, 6);
      try { localStorage.setItem(recentKey, JSON.stringify(next)); } catch (_err) {}
      renderRecent();
    };
    clearRecentBtn?.addEventListener("click", () => { try { localStorage.removeItem(recentKey); } catch (_err) {} renderRecent(); });
    renderRecent();

    function renderEmptyState(title, subtitle, iconClass = "bi-search") {
      resultsContainer.innerHTML = "";
      const box = document.createElement("div");
      box.className = "empty-state-box";
      box.innerHTML = `
        <i class="bi ${iconClass} empty-state-icon"></i>
        <p class="fw-medium text-dark mb-1"></p>
        <p class="small text-secondary mb-0"></p>
      `;
      box.querySelector("p.fw-medium").textContent = title;
      box.querySelector("p.small").textContent = subtitle;
      resultsContainer.appendChild(box);
    }

    function renderResults(payload) {
      resultsContainer.innerHTML = "";
      if (!payload.keywords.length) {
        metaBar.textContent = "Enter keywords to query indexed documents and reference images.";
        renderEmptyState(
          "Enterprise Search Ready",
          "Search keywords appearing in documents or reference image descriptions to view highlighted text and matching visuals."
        );
        return;
      }

      metaBar.textContent = `${payload.total_matches} matching document(s) for "${payload.query}" (${payload.mode.toUpperCase()} mode)`;

      if (!payload.results.length) {
        renderEmptyState(
          "No matching records found",
          `No indexed documents or reference images matched "${payload.query}".`,
          "bi-journal-x"
        );
        return;
      }

      payload.results.forEach((doc) => {
        const card = document.createElement("div");
        card.className = "search-result-card";

        const topRow = document.createElement("div");
        topRow.className = "d-flex justify-content-between align-items-start gap-2 flex-wrap";

        const left = document.createElement("div");
        const titleBtn = document.createElement("button");
        titleBtn.type = "button";
        titleBtn.className = "doc-title-btn d-inline-flex align-items-center gap-2 fs-6";
        const icon = document.createElement("i");
        icon.className = IMAGE_EXTENSIONS.has(doc.file_type)
          ? "bi bi-image text-primary"
          : "bi bi-file-earmark-text text-primary";
        titleBtn.appendChild(icon);
        titleBtn.appendChild(
          createHighlightedTextFragment(doc.filename, doc.matched_keywords)
        );
        titleBtn.addEventListener("click", () => openDocumentPreview(doc.document_id));

        const matchedPagesText =
          doc.matched_pages && doc.matched_pages.length
            ? ` · Matched Page(s): ${doc.matched_pages.join(", ")}`
            : "";

        const meta = document.createElement("div");
        meta.className = "small text-secondary mt-1";
        meta.textContent = `${doc.file_type.toUpperCase()} · ${formatNumber(doc.word_count)} words · ${doc.match_count} hit(s)${matchedPagesText}`;
        left.append(titleBtn, meta);

        const actions = document.createElement("div");
        actions.className = "d-flex gap-2 align-items-center flex-wrap";
        const relevance = document.createElement("div");
        relevance.className = "relevance-meter small text-secondary";
        const relevancePct = Math.max(8, Math.min(100, (doc.relevance_score || doc.match_count || 1) * 12));
        relevance.innerHTML = `<div class="d-flex justify-content-between"><span>Relevance</span><strong>${doc.relevance_score ?? doc.match_count ?? 0}</strong></div><div class="progress mt-1"><div class="progress-bar" style="width:${relevancePct}%"></div></div>`;
        actions.appendChild(relevance);

        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "btn btn-outline-primary btn-sm";
        viewBtn.innerHTML = '<i class="bi bi-eye me-1"></i>Inspect';
        viewBtn.addEventListener("click", () => openDocumentPreview(doc.document_id));

        const dlLink = document.createElement("a");
        dlLink.href = `/documents/${encodeURIComponent(doc.document_id)}/download`;
        dlLink.className = "btn btn-outline-secondary btn-sm";
        dlLink.innerHTML = '<i class="bi bi-download me-1"></i>Download';

        actions.append(viewBtn, dlLink);
        topRow.append(left, actions);
        card.appendChild(topRow);

        doc.snippets.forEach((snippetText) => {
          const snippetEl = document.createElement("div");
          snippetEl.className = "search-snippet";
          snippetEl.appendChild(
            createHighlightedTextFragment(snippetText, doc.matched_keywords)
          );
          card.appendChild(snippetEl);
        });

        // Render matching reference images / page visuals when available
        if (doc.images && doc.images.length > 0) {
          const visualWrapper = document.createElement("div");
          visualWrapper.className = "mt-3 pt-3 border-top";

          const kicker = document.createElement("div");
          kicker.className = "corp-section-kicker mb-2";
          kicker.innerHTML = `<i class="bi bi-images text-primary me-1"></i>Matching Reference Visuals (${doc.images.length})`;

          const grid = document.createElement("div");
          grid.className = "visual-asset-grid";
          doc.images.forEach((asset) => {
            grid.appendChild(createAssetThumbCard(asset, doc.filename));
          });

          visualWrapper.append(kicker, grid);
          card.appendChild(visualWrapper);
        }

        resultsContainer.appendChild(card);
      });
    }

    async function runSearch(query, mode, visualOnly) {
      const trimmed = query.trim();
      const urlParams = new URLSearchParams();
      if (trimmed) {
        urlParams.set("q", trimmed);
        urlParams.set("mode", mode);
        if (visualOnly) urlParams.set("visual_only", "true");
      }
      const targetUrl = trimmed ? `/search?${urlParams.toString()}` : "/search";
      window.history.replaceState({}, "", targetUrl);

      if (!trimmed) {
        renderResults({ query: "", keywords: [], mode, total_matches: 0, results: [] });
        return;
      }

      metaBar.textContent = "Querying indexed text and visual references...";
      resultsContainer.innerHTML = '<div class="surface-card p-3"><div class="skeleton-row"></div><div class="skeleton-row"></div><div class="skeleton-row"></div></div>';
      rememberSearch(trimmed);
      try {
        const apiParams = new URLSearchParams({
          q: trimmed,
          mode,
          visual_only: visualOnly ? "true" : "false",
        });
        const category = document.getElementById("searchCategoryFilter")?.value;
        const department = document.getElementById("searchDepartmentFilter")?.value;
        const workflow = document.getElementById("searchStatusFilter")?.value;
        if (category) apiParams.set("category", category);
        if (department) apiParams.set("department", department);
        if (workflow) apiParams.set("workflow_status", workflow);
        const data = await apiRequest(`/api/search?${apiParams.toString()}`);
        renderResults(data);
      } catch (err) {
        showToast(err.message, "danger");
        metaBar.textContent = "Search failed.";
      }
    }

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      runSearch(queryInput.value, modeSelect.value, visualOnlySwitch.checked);
    });

    modeSelect.addEventListener("change", () => {
      if (queryInput.value.trim()) {
        runSearch(queryInput.value, modeSelect.value, visualOnlySwitch.checked);
      }
    });

    visualOnlySwitch.addEventListener("change", () => {
      if (queryInput.value.trim()) {
        runSearch(queryInput.value, modeSelect.value, visualOnlySwitch.checked);
      }
    });

    clearBtn.addEventListener("click", () => {
      queryInput.value = "";
      visualOnlySwitch.checked = false;
      runSearch("", modeSelect.value, false);
    });

    const initialQuery = form.getAttribute("data-initial-query") || "";
    const initialMode = form.getAttribute("data-initial-mode") || "all";
    const initialVisualOnly = new URLSearchParams(window.location.search).get("visual_only") === "true";
    visualOnlySwitch.checked = initialVisualOnly;
    if (initialQuery.trim()) {
      runSearch(initialQuery, initialMode, initialVisualOnly);
    }
  }

  /* Page 4: Document Registry */
  function initDocumentsPage() {
    const root = document.getElementById("documentsPageRoot");
    if (!root) return;

    const filterInput = document.getElementById("tableFilterInput");
    const refreshBtn = document.getElementById("refreshDocumentsBtn");
    const tableBody = document.getElementById("documentsTableBody");
    const countLabel = document.getElementById("libraryCountLabel");
    const typeButtons = document.querySelectorAll("#fileTypeFilterGroup button");
    const sortSelect = document.getElementById("documentSortSelect");

    function renderTable() {
      const term = filterInput.value.trim().toLowerCase();
      const sorted = [...state.documents].sort((a, b) => {
        const mode = sortSelect?.value || "newest";
        if (mode === "oldest") return String(a.upload_timestamp).localeCompare(String(b.upload_timestamp));
        if (mode === "name") return String(a.filename).localeCompare(String(b.filename));
        if (mode === "size") return (b.file_size || 0) - (a.file_size || 0);
        if (mode === "words") return (b.word_count || 0) - (a.word_count || 0);
        if (mode === "visuals") return (b.asset_count || 0) - (a.asset_count || 0);
        return String(b.upload_timestamp).localeCompare(String(a.upload_timestamp));
      });
      const filtered = sorted.filter((doc) => {
        const ext = doc.file_type.toLowerCase();
        let typeOk = true;
        if (state.activeTypeFilter === "images") {
          typeOk = IMAGE_EXTENSIONS.has(ext);
        } else if (state.activeTypeFilter !== "all") {
          typeOk = ext === state.activeTypeFilter;
        }

        const termOk =
          !term ||
          doc.filename.toLowerCase().includes(term) ||
          ext.includes(term);
        return typeOk && termOk;
      });

      countLabel.textContent = `${filtered.length} of ${state.documents.length} artifact(s)`;
      tableBody.innerHTML = "";

      if (!filtered.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = 10;
        cell.className = "text-center py-5 text-secondary";
        cell.textContent = state.documents.length
          ? "No artifacts match the active filter."
          : "No artifacts ingested yet. Open Ingestion & Upload to add a PDF, TXT, or reference image.";
        row.appendChild(cell);
        tableBody.appendChild(row);
        return;
      }

      filtered.forEach((doc) => {
        const tr = document.createElement("tr");

        const nameTd = document.createElement("td");
        nameTd.className = "ps-4";
        const nameWrap = document.createElement("div");
        nameWrap.className = "d-flex align-items-center gap-2 min-w-0";
        const nameBtn = document.createElement("button");
        nameBtn.type = "button";
        nameBtn.className = "doc-title-btn text-truncate";
        nameBtn.textContent = doc.filename;
        nameBtn.title = doc.filename;
        nameBtn.addEventListener("click", () => openDocumentPreview(doc.document_id));
        nameWrap.append(fileTypeIcon(doc.file_type), nameBtn);
        nameTd.appendChild(nameWrap);

        const patientTd = document.createElement("td");
        patientTd.innerHTML = doc.patient_name ? `<div class="fw-semibold">${doc.patient_name}</div><div class="small text-secondary">${doc.patient_mrn || ""}</div>` : '<span class="text-secondary">Unassigned</span>';

        const categoryTd = document.createElement("td");
        const categoryBadge = document.createElement("span");
        categoryBadge.className = "clinical-chip";
        categoryBadge.textContent = doc.category || doc.file_type.toUpperCase();
        categoryTd.appendChild(categoryBadge);

        const sizeTd = document.createElement("td");
        sizeTd.textContent = formatBytes(doc.file_size);

        const departmentTd = document.createElement("td");
        departmentTd.textContent = doc.department || "—";

        const workflowTd = document.createElement("td");
        const workflowBadge = document.createElement("span");
        workflowBadge.className = `badge ${doc.workflow_status === "verified" ? "status-verified" : "status-pending"}`;
        workflowBadge.textContent = doc.workflow_status === "verified" ? "Verified" : "Pending Review";
        workflowTd.appendChild(workflowBadge);

        const visualsTd = document.createElement("td");
        visualsTd.textContent = formatNumber(doc.asset_count || 0);

        const dateTd = document.createElement("td");
        dateTd.className = "small text-secondary";
        dateTd.textContent = formatDate(doc.upload_timestamp);

        const actionsTd = document.createElement("td");
        actionsTd.className = "text-end pe-4";
        const btnGroup = document.createElement("div");
        btnGroup.className = "btn-group btn-group-sm";

        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "btn btn-outline-primary";
        viewBtn.innerHTML = '<i class="bi bi-eye"></i>';
        viewBtn.title = "Inspect text & visuals";
        viewBtn.addEventListener("click", () => openDocumentPreview(doc.document_id));

        const dlLink = document.createElement("a");
        dlLink.href = `/documents/${encodeURIComponent(doc.document_id)}/download`;
        dlLink.className = "btn btn-outline-secondary";
        dlLink.innerHTML = '<i class="bi bi-download"></i>';
        dlLink.title = "Download original";

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-outline-danger";
        delBtn.innerHTML = '<i class="bi bi-trash"></i>';
        delBtn.title = "Delete artifact";
        delBtn.addEventListener("click", () =>
          promptDeleteDocument(doc, async () => {
            await loadDocuments();
          })
        );

        btnGroup.append(viewBtn, dlLink, delBtn);
        actionsTd.appendChild(btnGroup);

        if (doc.workflow_status !== "verified") {
          const verifyBtn = document.createElement("button");
          verifyBtn.type = "button";
          verifyBtn.className = "btn btn-outline-success";
          verifyBtn.innerHTML = '<i class="bi bi-check2-circle"></i>';
          verifyBtn.title = "Verify medical record";
          verifyBtn.addEventListener("click", async () => {
            try {
              await apiRequest(`/api/documents/${encodeURIComponent(doc.document_id)}/verify`, { method: "POST" });
              showToast("Medical record verified.", "success");
              await loadDocuments();
            } catch (err) { showToast(err.message, "danger"); }
          });
          btnGroup.appendChild(verifyBtn);
        }
        tr.append(nameTd, patientTd, categoryTd, sizeTd, departmentTd, workflowTd, visualsTd, dateTd, actionsTd);
        tableBody.appendChild(tr);
      });
    }

    async function loadDocuments() {
      try {
        const payload = await apiRequest("/api/documents");
        state.documents = payload.documents || [];
        updateSidebarCount(state.documents.length);
        renderTable();
      } catch (err) {
        showToast(`Failed to load registry: ${err.message}`, "danger");
      }
    }

    filterInput.addEventListener("input", renderTable);
    sortSelect?.addEventListener("change", renderTable);
    refreshBtn.addEventListener("click", async () => {
      await loadDocuments();
      showToast("Registry refreshed.", "info");
    });

    typeButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        typeButtons.forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.activeTypeFilter = btn.getAttribute("data-type-filter") || "all";
        renderTable();
      });
    });

    loadDocuments();
  }

  /* Page 5: Telemetry & Cloud Readiness */
  function initStatisticsPage() {
    const root = document.getElementById("statisticsPageRoot");
    if (!root) return;

    const breakdownBody = document.getElementById("extensionBreakdownBody");
    const latestUploadEl = document.getElementById("infoLatestUpload");
    const refreshBtn = document.getElementById("refreshStatsBtn");
    const healthBtn = document.getElementById("checkHealthBtn");
    const healthBanner = document.getElementById("healthStatusBanner");

    async function loadStats() {
      try {
        const stats = await apiRequest("/api/stats");
        renderKpiCards(stats);
        if (latestUploadEl) {
          latestUploadEl.textContent = stats.latest_upload_at
            ? formatDate(stats.latest_upload_at)
            : "None yet";
        }

        const breakdown = (stats.by_category && stats.by_category.length ? stats.by_category.map((x) => ({ file_type: x.category, count: x.count, total_words: 0, total_bytes: 0 })) : stats.by_extension) || [];
        breakdownBody.innerHTML = "";
        if (!breakdown.length) {
          breakdownBody.innerHTML =
            '<p class="text-secondary small mb-0">Ingest artifacts to view repository distribution metrics.</p>';
          return;
        }

        const totalDocs = Math.max(1, stats.total_documents);
        breakdown.forEach((item) => {
          const pct = Math.round((item.count / totalDocs) * 100);
          const row = document.createElement("div");
          row.className = "mb-3";
          row.innerHTML = `
            <div class="d-flex justify-content-between small mb-1">
              <span class="fw-semibold text-uppercase">.${item.file_type}</span>
              <span class="text-secondary">${item.count} artifact(s) &middot; ${formatNumber(item.total_words)} words &middot; ${formatBytes(item.total_bytes)}</span>
            </div>
            <div class="progress" style="height: 8px;">
              <div class="progress-bar bg-primary" role="progressbar" style="width: ${pct}%" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"></div>
            </div>
          `;
          breakdownBody.appendChild(row);
        });
      } catch (err) {
        showToast(`Failed to load telemetry: ${err.message}`, "danger");
      }
    }

    refreshBtn?.addEventListener("click", async () => {
      await loadStats();
      showToast("Telemetry refreshed.", "info");
    });

    healthBtn?.addEventListener("click", async () => {
      try {
        const data = await apiRequest("/health");
        healthBanner.innerHTML = `
          <span class="badge text-bg-success me-1">Healthy</span>
          Operational: Repository=<code>${data.database_backend}</code>, Object Store=<code>${data.storage_backend}</code>
        `;
      } catch (err) {
        healthBanner.innerHTML = `
          <span class="badge text-bg-danger me-1">Error</span> ${err.message}
        `;
      }
    });

    loadStats();
  }

  function initPatientsPage() {
    const root = document.getElementById("patientsPageRoot");
    if (!root) return;
    const grid = document.getElementById("patientGrid");
    const search = document.getElementById("patientSearchInput");
    const count = document.getElementById("patientCountLabel");
    const form = document.getElementById("patientForm");
    const feedback = document.getElementById("patientFeedback");
    async function loadPatients() {
      const q = encodeURIComponent(search?.value.trim() || "");
      try {
        const data = await apiRequest(`/api/patients?q=${q}&limit=500`);
        const patients = data.patients || [];
        if (count) count.textContent = `${patients.length} patient(s) registered`;
        grid.innerHTML = "";
        if (!patients.length) { grid.innerHTML = '<div class="empty-state-box"><i class="bi bi-people empty-state-icon"></i><p class="fw-semibold mb-1">No patients found</p><p class="small text-secondary mb-0">Register the first patient using the form.</p></div>'; return; }
        patients.forEach((patient) => {
          const card = document.createElement("article"); card.className = "patient-card";
          const initials = patient.full_name.split(" ").map((x) => x[0]).slice(0, 2).join("").toUpperCase();
          card.innerHTML = `<div class="d-flex align-items-start gap-3"><div class="patient-avatar"></div><div class="min-w-0 flex-grow-1"><div class="fw-bold text-truncate"></div><span class="mrn-badge"></span></div></div><div class="d-flex flex-wrap gap-1 mt-3"></div><div class="small text-secondary mt-3"></div><div class="d-flex gap-2 mt-3"><a class="btn btn-outline-primary btn-sm flex-grow-1" href="/documents"><i class="bi bi-folder2-open me-1"></i>Records</a><a class="btn btn-primary btn-sm flex-grow-1" href="/upload"><i class="bi bi-cloud-arrow-up me-1"></i>Upload</a></div>`;
          card.querySelector(".patient-avatar").textContent = initials;
          card.querySelector(".fw-bold").textContent = patient.full_name;
          card.querySelector(".mrn-badge").textContent = patient.mrn;
          const chips = card.querySelector(".d-flex.flex-wrap");
          [patient.blood_group && `Blood ${patient.blood_group}`, patient.primary_department, `${patient.document_count || 0} record(s)`].filter(Boolean).forEach((label) => { const chip=document.createElement("span"); chip.className="clinical-chip"; chip.textContent=label; chips.appendChild(chip); });
          card.querySelector(".small.text-secondary").textContent = [patient.allergies && `Allergies: ${patient.allergies}`, patient.chronic_conditions && `Conditions: ${patient.chronic_conditions}`, patient.phone].filter(Boolean).join(" · ") || "No clinical alerts recorded.";
          grid.appendChild(card);
        });
      } catch (err) { showToast(err.message, "danger"); }
    }
    search?.addEventListener("input", () => { clearTimeout(search._timer); search._timer = setTimeout(loadPatients, 250); });
    form?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const payload = Object.fromEntries(new FormData(form).entries());
      try {
        const data = await apiRequest("/api/patients", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
        feedback.className = "alert alert-success mt-3 mb-0 py-2 small";
        feedback.textContent = `${data.patient.full_name} registered with MRN ${data.patient.mrn}.`;
        form.reset(); await loadPatients(); showToast("Patient registered.", "success");
      } catch (err) { feedback.className = "alert alert-danger mt-3 mb-0 py-2 small"; feedback.textContent = err.message; }
    });
    loadPatients();
  }

  function initAuditPage() {
    const root = document.getElementById("auditPageRoot");
    if (!root) return;
    const body = document.getElementById("auditTableBody");
    async function loadAudit() {
      try {
        const data = await apiRequest("/api/audit?limit=200");
        body.innerHTML = "";
        (data.audit_log || []).forEach((entry) => {
          const row = document.createElement("tr");
          [formatDate(entry.created_at), entry.username || "system", entry.role || "—", entry.action, entry.details || entry.entity_id || "—", entry.ip_address || "—"].forEach((value, idx) => { const td=document.createElement("td"); if(idx===0) td.className="ps-4 small"; td.textContent=value; row.appendChild(td); });
          body.appendChild(row);
        });
        if (!data.audit_log?.length) body.innerHTML = '<tr><td colspan="6" class="text-center py-4 text-secondary">No audit activity yet.</td></tr>';
      } catch (err) { showToast(err.message, "danger"); }
    }
    document.getElementById("refreshAuditBtn")?.addEventListener("click", loadAudit);
    loadAudit();
  }

  document.addEventListener("DOMContentLoaded", () => {
    setupSharedShell();
    initOverviewPage();
    initUploadPage();
    initSearchPage();
    initDocumentsPage();
    initStatisticsPage();
    initPatientsPage();
    initAuditPage();
  });
})();
