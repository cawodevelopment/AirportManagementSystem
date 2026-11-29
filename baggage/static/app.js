const api = "/baggage";
const canWrite = document.body.dataset.canWrite === "true";
const canDelete = document.body.dataset.canDelete === "true";
const list = document.querySelector("#baggage-list");
const message = document.querySelector("#message");
const editDialog = document.querySelector("#edit-dialog");
let baggage = [];

function showMessage(text, isError = false) {
    message.textContent = text;
    message.classList.toggle("error", isError);
}

function csrfToken() {
    const cookie = document.cookie.split("; ").find((item) => item.startsWith("csrf_access_token="));
    return cookie ? decodeURIComponent(cookie.split("=").slice(1).join("=")) : "";
}

async function requestJson(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = new Headers(options.headers || {});
    if (options.body) headers.set("Content-Type", "application/json");
    if (["POST", "PUT", "DELETE"].includes(method)) {
        headers.set("X-CSRF-TOKEN", csrfToken());
    }

    const response = await fetch(url, {
        ...options,
        headers,
        credentials: "same-origin",
    });
    if (response.redirected && response.url.includes("/auth/login")) {
        window.location.assign("/auth/login");
        throw new Error("Please sign in again.");
    }

    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
        if (response.status === 401) {
            window.location.assign("/auth/login");
            throw new Error("Please sign in again.");
        }
        throw new Error(body.error?.message || body.error || `Request failed (${response.status})`);
    }
    return body;
}

function formatDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}

function addCell(row, value, className = "") {
    const cell = document.createElement("td");
    cell.textContent = value;
    if (className) cell.className = className;
    row.append(cell);
    return cell;
}

function renderBaggage(records) {
    list.replaceChildren();
    if (!records.length) {
        const row = document.createElement("tr");
        const cell = addCell(row, "No baggage records found.", "muted");
        cell.colSpan = canWrite ? 7 : 6;
        list.append(row);
        return;
    }

    records.forEach((item) => {
        const row = document.createElement("tr");
        addCell(row, item.baggage_tag);
        addCell(row, String(item.check_in_id));
        addCell(row, `${Number(item.weight_kg).toFixed(2)} kg`);
        addCell(row, item.baggage_type.replaceAll("_", " "));
        addCell(row, item.status, `status status-${item.status.toLowerCase()}`);
        addCell(row, formatDate(item.registered_at));

        if (canWrite) {
            const actions = document.createElement("td");
            const edit = document.createElement("button");
            edit.className = "secondary";
            edit.dataset.editId = item.id;
            edit.textContent = "Edit";
            actions.append(edit);
            if (canDelete) {
                const remove = document.createElement("button");
                remove.className = "danger";
                remove.dataset.deleteId = item.id;
                remove.textContent = "Delete";
                actions.append(remove);
            }
            row.append(actions);
        }
        list.append(row);
    });
}

async function loadBaggage(successMessage = "") {
    const query = new URLSearchParams();
    const bookingId = document.querySelector("#booking-filter").value.trim();
    const status = document.querySelector("#status-filter").value;
    const checkInId = document.querySelector("#check-in-filter").value.trim();
    const tag = document.querySelector("#tag-filter").value.trim();
    if (status) query.set("status", status);
    if (checkInId) query.set("check_in_id", checkInId);
    if (tag) query.set("tag", tag);
    const queryString = query.toString();
    const suffix = queryString ? `?${queryString}` : "";
    const endpoint = bookingId
        ? `${api}/booking/${encodeURIComponent(bookingId)}`
        : `${api}/`;

    const row = document.createElement("tr");
    const cell = addCell(row, "Loading baggage...", "muted");
    cell.colSpan = canWrite ? 7 : 6;
    list.replaceChildren(row);
    try {
        const records = await requestJson(`${endpoint}${suffix}`);
        if (!Array.isArray(records)) throw new Error("The baggage list response was invalid.");
        baggage = records;
        renderBaggage(baggage);
        showMessage(successMessage);
    } catch (error) {
        const errorRow = document.createElement("tr");
        const errorCell = addCell(errorRow, "Unable to load baggage.", "muted");
        errorCell.colSpan = canWrite ? 7 : 6;
        list.replaceChildren(errorRow);
        showMessage(error.message, true);
    }
}

function formValues(form) {
    const values = Object.fromEntries(new FormData(form));
    values.check_in_id = Number(values.check_in_id);
    values.weight_kg = Number(values.weight_kg);
    values.baggage_type = values.baggage_type.toUpperCase();
    const tag = values.baggage_tag.trim().toUpperCase();
    if (tag) values.baggage_tag = tag;
    else delete values.baggage_tag;
    return values;
}

document.querySelector("#filters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadBaggage();
});
document.querySelector("#refresh").addEventListener("click", () => loadBaggage());
document.querySelector("#status-filter").addEventListener("change", () => loadBaggage());

if (canWrite) {
    document.querySelector("#register-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            await requestJson(`${api}/`, {
                method: "POST",
                body: JSON.stringify(formValues(event.currentTarget)),
            });
            event.currentTarget.reset();
            await loadBaggage("Baggage registered.");
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    list.addEventListener("click", async (event) => {
        const editButton = event.target.closest("[data-edit-id]");
        const deleteButton = event.target.closest("[data-delete-id]");
        try {
            if (editButton) {
                const item = baggage.find((record) => String(record.id) === editButton.dataset.editId);
                if (!item) throw new Error("This baggage record is no longer available. Refresh and try again.");
                document.querySelector("#edit-id").value = item.id;
                document.querySelector("#edit-check-in-id").value = item.check_in_id;
                document.querySelector("#edit-weight").value = item.weight_kg;
                document.querySelector("#edit-baggage-type").value = item.baggage_type;
                document.querySelector("#edit-baggage-tag").value = item.baggage_tag;
                editDialog.showModal();
            } else if (deleteButton && canDelete && window.confirm("Delete this baggage record?")) {
                await requestJson(`${api}/${encodeURIComponent(deleteButton.dataset.deleteId)}`, {
                    method: "DELETE",
                });
                await loadBaggage("Baggage record deleted.");
            }
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    document.querySelector("#edit-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const id = document.querySelector("#edit-id").value;
        try {
            await requestJson(`${api}/${encodeURIComponent(id)}`, {
                method: "PUT",
                body: JSON.stringify(formValues(event.currentTarget)),
            });
            editDialog.close();
            await loadBaggage("Baggage record updated.");
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    document.querySelector("#close-edit").addEventListener("click", () => editDialog.close());
    document.querySelector("#cancel-edit").addEventListener("click", () => editDialog.close());
}

loadBaggage();
