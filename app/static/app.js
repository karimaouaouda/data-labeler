const toast = (title, message = "", type = "success") => {
  const stack = document.querySelector(".toast-stack");
  if (!stack) return;
  const item = document.createElement("div");
  item.className = `toast ${type}`;
  item.innerHTML = `<div><strong></strong><span></span></div>`;
  item.querySelector("strong").textContent = title;
  item.querySelector("span").textContent = message;
  stack.appendChild(item);
  window.setTimeout(() => item.remove(), 4200);
};

const humanFileSize = (bytes) => {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

const updateImagePreview = (input) => {
  const picker = input.closest(".image-picker");
  const empty = picker?.querySelector(".image-empty");
  const preview = picker?.querySelector(".image-preview");
  const image = preview?.querySelector("img");
  const meta = preview?.querySelector(".preview-meta");
  const file = input.files?.[0];
  if (!picker || !empty || !preview || !image) return;

  if (!file) {
    image.removeAttribute("src");
    empty.hidden = false;
    preview.hidden = true;
    return;
  }

  image.src = URL.createObjectURL(file);
  if (meta) meta.textContent = `${file.name} · ${humanFileSize(file.size)}`;
  empty.hidden = true;
  preview.hidden = false;
};

document.querySelectorAll(".native-file-input").forEach((input) => {
  input.addEventListener("change", () => updateImagePreview(input));
  input.closest(".image-picker")?.querySelector(".clear-image")?.addEventListener("click", () => {
    input.value = "";
    updateImagePreview(input);
  });
});

const form = document.querySelector("#capture-form");
form?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!form.reportValidity()) return;

  const submit = form.querySelector('[type="submit"]');
  const original = submit.innerHTML;
  submit.disabled = true;
  submit.querySelector("span").textContent = "Saving…";

  try {
    const response = await fetch("/api/records", {
      method: "POST",
      body: new FormData(form),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "The record could not be saved.");

    form.reset();
    document.querySelectorAll(".native-file-input").forEach(updateImagePreview);
    const count = document.querySelector("#record-count");
    if (count) count.textContent = String(Number(count.textContent || 0) + 1);
    document.querySelectorAll(".nav-count").forEach((item) => {
      item.textContent = String(Number(item.textContent || 0) + 1);
    });
    toast("Observation saved", `Record ${payload.id.slice(0, 8)} is now part of the dataset.`);
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (error) {
    toast("Could not save", error.message, "error");
  } finally {
    submit.disabled = false;
    submit.innerHTML = original;
  }
});

const cameraDialog = document.querySelector("#camera-dialog");
let cameraStream = null;
let cameraTarget = null;
let facingMode = "environment";

const stopCamera = () => {
  cameraStream?.getTracks().forEach((track) => track.stop());
  cameraStream = null;
};

const startCamera = async () => {
  stopCamera();
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Live camera is not supported in this browser.");
  }
  cameraStream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: facingMode } },
    audio: false,
  });
  cameraDialog.querySelector("video").srcObject = cameraStream;
};

document.querySelectorAll(".live-camera-button").forEach((button) => {
  if (!navigator.mediaDevices?.getUserMedia) button.hidden = true;
  button.addEventListener("click", async () => {
    cameraTarget = document.querySelector(`#${CSS.escape(button.dataset.cameraFor)}`);
    try {
      await startCamera();
      cameraDialog.showModal();
    } catch (error) {
      toast("Camera unavailable", `${error.message} You can still use “Take or choose photo”.`, "error");
    }
  });
});

cameraDialog?.querySelector("[data-close-camera]")?.addEventListener("click", () => cameraDialog.close());
cameraDialog?.addEventListener("close", stopCamera);
cameraDialog?.addEventListener("cancel", stopCamera);
cameraDialog?.querySelector(".switch-camera-button")?.addEventListener("click", async () => {
  facingMode = facingMode === "environment" ? "user" : "environment";
  try {
    await startCamera();
  } catch (error) {
    toast("Could not switch camera", error.message, "error");
  }
});

cameraDialog?.querySelector(".shutter-button")?.addEventListener("click", () => {
  const video = cameraDialog.querySelector("video");
  const canvas = cameraDialog.querySelector("canvas");
  if (!cameraTarget || !video.videoWidth) return;
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext("2d").drawImage(video, 0, 0);
  canvas.toBlob((blob) => {
    if (!blob) return;
    const transfer = new DataTransfer();
    transfer.items.add(new File([blob], `camera-${Date.now()}.jpg`, { type: "image/jpeg" }));
    cameraTarget.files = transfer.files;
    cameraTarget.dispatchEvent(new Event("change", { bubbles: true }));
    cameraDialog.close();
  }, "image/jpeg", 0.92);
});

document.querySelectorAll(".record-time").forEach((element) => {
  const date = new Date(element.dataset.date);
  if (!Number.isNaN(date.valueOf())) {
    element.textContent = new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);
  }
});

const search = document.querySelector("#record-search");
const searchValue = document.querySelector("#record-search-value");
const recordsSearch = document.querySelector("[data-records-search]");

if (search && searchValue) {
  search.value = searchValue.value || "";
  search.placeholder = "Search all records...";
}

recordsSearch?.addEventListener("submit", () => {
  const query = search?.value.trim() || "";
  if (searchValue) {
    searchValue.value = query;
    searchValue.disabled = !query;
  }
});

const categoryFilter = document.querySelector("#record-category");
const recordsFilter = document.querySelector("[data-records-filter]");
recordsFilter?.addEventListener("submit", () => {
  if (categoryFilter && !categoryFilter.value) {
    categoryFilter.disabled = true;
  }
});
categoryFilter?.addEventListener("change", () => {
  if (categoryFilter.form?.requestSubmit) {
    categoryFilter.form.requestSubmit();
  } else {
    categoryFilter.form?.submit();
  }
});

const editDialog = document.querySelector("#edit-record-dialog");
const editForm = document.querySelector("#edit-record-form");
let editingRecordId = null;

const closeEditDialog = () => {
  if (editDialog?.open) editDialog.close();
};

document.querySelectorAll("[data-close-edit]").forEach((button) => {
  button.addEventListener("click", closeEditDialog);
});

document.querySelectorAll("[data-edit-record]").forEach((button) => {
  button.addEventListener("click", async () => {
    const recordId = button.dataset.editRecord;
    button.disabled = true;
    try {
      const response = await fetch(`/api/records/${encodeURIComponent(recordId)}`);
      const record = await response.json();
      if (!response.ok) throw new Error(record.detail || "The record could not be loaded.");

      editingRecordId = record.id;
      const code = editDialog.querySelector("#edit-record-code");
      if (code) code.textContent = record.id;

      const image = editDialog.querySelector("#edit-record-image");
      const firstImage = Object.values(record.images || {})[0];
      if (image) {
        image.hidden = !firstImage;
        if (firstImage) image.src = firstImage.url;
      }

      editDialog.querySelectorAll("[data-edit-field]").forEach((control) => {
        const value = record.values?.[control.dataset.editField];
        if (control.type === "checkbox") {
          control.checked = Boolean(value);
        } else if (control.multiple) {
          const selected = new Set(Array.isArray(value) ? value.map(String) : []);
          Array.from(control.options).forEach((option) => {
            option.selected = selected.has(option.value);
          });
        } else {
          control.value = value ?? "";
        }
      });

      editDialog.showModal();
    } catch (error) {
      toast("Could not edit record", error.message, "error");
    } finally {
      button.disabled = false;
    }
  });
});

editForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!editingRecordId || !editForm.reportValidity()) return;

  const submit = editForm.querySelector('[type="submit"]');
  const original = submit.innerHTML;
  submit.disabled = true;
  submit.querySelector("span").textContent = "Saving...";

  try {
    const response = await fetch(`/api/records/${encodeURIComponent(editingRecordId)}`, {
      method: "PATCH",
      body: new FormData(editForm),
    });
    const record = await response.json();
    if (!response.ok) throw new Error(record.detail || "The record could not be updated.");

    closeEditDialog();
    toast("Record updated", `Record ${record.id.slice(0, 8)} now has the latest annotations.`);
    window.setTimeout(() => window.location.reload(), 450);
  } catch (error) {
    toast("Could not save changes", error.message, "error");
  } finally {
    submit.disabled = false;
    submit.innerHTML = original;
  }
});

document.querySelectorAll("[data-delete-record]").forEach((button) => {
  button.addEventListener("click", async () => {
    const recordId = button.dataset.deleteRecord;
    if (!window.confirm("Delete this record and its image? This cannot be undone.")) return;
    button.disabled = true;
    try {
      const response = await fetch(`/api/records/${encodeURIComponent(recordId)}`, { method: "DELETE" });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || "Delete failed.");
      button.closest(".record-card")?.remove();
      const visible = document.querySelectorAll(".record-card:not([hidden])").length;
      const count = document.querySelector("#visible-count");
      if (count) count.textContent = String(visible);
      toast("Record deleted", `Record ${recordId.slice(0, 8)} and its image were removed.`);
      if (document.querySelector(".records-page")?.dataset.activeView === "duplicates") {
        window.setTimeout(() => window.location.reload(), 450);
      }
    } catch (error) {
      button.disabled = false;
      toast("Could not delete", error.message, "error");
    }
  });
});
