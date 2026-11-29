const api = "/check-ins";
const canModify = document.body.dataset.canModify === "true";
const list = document.querySelector("#checkin-list");
const message = document.querySelector("#message");
const editDialog = document.querySelector("#edit-dialog");
let checkins = [];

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
    if (["POST", "PUT"].includes(method)) {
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

function renderCheckins(records) {
    list.replaceChildren();
    if (!records.length) {
        const row = document.createElement("tr");
        const cell = addCell(row, "No check-ins found.", "muted");
        cell.colSpan = canModify ? 7 : 6;
        list.append(row);
        return;
    }

    records.forEach((item) => {
        const row = document.createElement("tr");
        addCell(row, item.booking_id);
        addCell(row, item.passenger_id);
        addCell(row, item.seat_number || "—");
        addCell(row, String(item.baggage_count));
        addCell(row, item.status.replaceAll("_", " "), `status status-${item.status.toLowerCase()}`);
        addCell(row, formatDate(item.checked_in_at));

        if (canModify) {
            const actions = document.createElement("td");
            actions.className = "actions";
            const edit = document.createElement("button");
            edit.className = "secondary";
            edit.dataset.editId = item.id;
            edit.textContent = "Edit";
            actions.append(edit);
            if (item.status !== "CANCELLED") {
                const cancel = document.createElement("button");
                cancel.className = "danger";
                cancel.dataset.cancelId = item.id;
                cancel.textContent = "Cancel check-in";
                actions.append(cancel);
            }
            row.append(actions);
        }
        list.append(row);
    });
}

async function loadCheckins(successMessage = "") {
    const bookingId = document.querySelector("#booking-filter").value.trim();
    const endpoint = bookingId
        ? `${api}/booking/${encodeURIComponent(bookingId)}`
        : api;

    const row = document.createElement("tr");
    const cell = addCell(row, "Loading check-ins...", "muted");
    cell.colSpan = canModify ? 7 : 6;
    list.replaceChildren(row);
    try {
        const response = await requestJson(endpoint);
        const records = response.checkins;
        if (!Array.isArray(records)) throw new Error("The check-ins response was invalid.");
        checkins = records;
        renderCheckins(checkins);
        showMessage(successMessage);
    } catch (error) {
        const errorRow = document.createElement("tr");
        const errorCell = addCell(errorRow, "Unable to load check-ins.", "muted");
        errorCell.colSpan = canModify ? 7 : 6;
        list.replaceChildren(errorRow);
        showMessage(error.message, true);
    }
}

function formValues(form) {
    const values = Object.fromEntries(new FormData(form));
    values.booking_id = values.booking_id.trim();
    values.passenger_id = values.passenger_id.trim();
    values.seat_number = values.seat_number.trim() || null;
    values.baggage_count = Number(values.baggage_count);
    if (values.status) values.status = values.status.toUpperCase();
    return values;
}

document.querySelector("#filters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadCheckins();
});
document.querySelector("#refresh").addEventListener("click", () => loadCheckins());

if (canModify) {
    document.querySelector("#create-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
            await requestJson(api, {
                method: "POST",
                body: JSON.stringify(formValues(event.currentTarget)),
            });
            event.currentTarget.reset();
            await loadCheckins("Check-in registered.");
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    list.addEventListener("click", async (event) => {
        const target = event.target;
        if (!(target instanceof Element)) return;
        const editButton = target.closest("[data-edit-id]");
        const cancelButton = target.closest("[data-cancel-id]");
        try {
            if (editButton) {
                const item = checkins.find((record) => String(record.id) === editButton.dataset.editId);
                if (!item) throw new Error("This check-in is no longer available. Refresh and try again.");
                document.querySelector("#edit-id").value = item.id;
                document.querySelector("#edit-booking-id").value = item.booking_id;
                document.querySelector("#edit-passenger-id").value = item.passenger_id;
                document.querySelector("#edit-seat-number").value = item.seat_number || "";
                document.querySelector("#edit-baggage-count").value = item.baggage_count;
                document.querySelector("#edit-status").value = item.status;
                editDialog.showModal();
            } else if (cancelButton && window.confirm("Cancel this check-in?")) {
                await requestJson(`${api}/${encodeURIComponent(cancelButton.dataset.cancelId)}/cancel`, {
                    method: "PUT",
                });
                await loadCheckins("Check-in cancelled.");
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
            await loadCheckins("Check-in updated.");
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    document.querySelector("#close-edit").addEventListener("click", () => editDialog.close());
    document.querySelector("#cancel-edit").addEventListener("click", () => editDialog.close());
}

loadCheckins();
