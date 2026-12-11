const api = "/baggage";
const editActionTemplate = document.querySelector("#edit-action-template");
const deleteActionTemplate = document.querySelector("#delete-action-template");
const hasActionsColumn = document.querySelector("#actions-column") !== null;
const isPassenger = document.body.dataset.role === "PASSENGER";
const list = document.querySelector("#baggage-list");
const message = document.querySelector("#message");
const editDialog = document.querySelector("#edit-dialog");
let baggage = [];
let bookingOptions = [];
let bookingsById = new Map();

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

function bookingLabel(bookingId) {
    const booking = bookingsById.get(String(bookingId));
    if (!booking) return `Booking ID ${bookingId}`;
    if (isPassenger) return booking.booking_reference;
    return `${booking.booking_reference} (Booking ${booking.id}) — ${booking.passenger_name} (Account ${booking.user_id})`;
}

function populateBookingSelect(select, includeAll = false, allowCancelled = false) {
    select.replaceChildren(new Option(includeAll ? "All bookings" : "Select a booking", ""));
    for (const booking of bookingOptions) {
        const option = new Option(bookingLabel(booking.id), String(booking.id));
        option.disabled = !allowCancelled && booking.status === "CANCELLED";
        select.add(option);
    }
    select.disabled = !includeAll && !allowCancelled && !bookingOptions.some(booking => booking.status !== "CANCELLED");
}

async function loadBookingOptions() {
    const result = await requestJson(`${api}/options`);
    if (!Array.isArray(result.bookings)) {
        throw new Error("The booking list response was invalid.");
    }
    bookingOptions = result.bookings;
    bookingsById = new Map(bookingOptions.map(booking => [String(booking.id), booking]));
    const createSelect = document.querySelector("#booking-id");
    const editSelect = document.querySelector("#edit-booking-id");
    const filterSelect = document.querySelector("#booking-filter");
    if (createSelect) populateBookingSelect(createSelect);
    if (editSelect) populateBookingSelect(editSelect, false, true);
    if (filterSelect) populateBookingSelect(filterSelect, true, true);
}

function renderBaggage(records) {
    list.replaceChildren();
    if (!records.length) {
        const row = document.createElement("tr");
        const cell = addCell(row, "No baggage records found.", "muted");
        cell.colSpan = hasActionsColumn ? 7 : 6;
        list.append(row);
        return;
    }

    records.forEach((item) => {
        const row = document.createElement("tr");
        addCell(row, item.baggage_tag);
        addCell(row, bookingLabel(item.booking_id));
        addCell(row, `${Number(item.weight_kg).toFixed(2)} kg`);
        addCell(row, item.baggage_type.replaceAll("_", " "));
        addCell(row, item.status, `status status-${item.status.toLowerCase()}`);
        addCell(row, formatDate(item.registered_at));

        if (editActionTemplate) {
            const actions = document.createElement("td");
            const buttons = document.createElement("div");
            buttons.className = "actions";
            const edit = editActionTemplate.content.firstElementChild.cloneNode(true);
            edit.dataset.editId = item.id;
            buttons.append(edit);
            if (deleteActionTemplate) {
                const remove = deleteActionTemplate.content.firstElementChild.cloneNode(true);
                remove.dataset.deleteId = item.id;
                buttons.append(remove);
            }
            actions.append(buttons);
            row.append(actions);
        }
        list.append(row);
    });
}

async function loadBaggage(successMessage = "") {
    const query = new URLSearchParams();
    const bookingId = document.querySelector("#booking-filter").value.trim();
    const status = document.querySelector("#status-filter").value;
    const tag = document.querySelector("#tag-filter").value.trim();
    if (status) query.set("status", status);
    if (tag) query.set("tag", tag);
    const queryString = query.toString();
    const suffix = queryString ? `?${queryString}` : "";
    const endpoint = bookingId
        ? `${api}/booking/${encodeURIComponent(bookingId)}`
        : `${api}/`;

    const row = document.createElement("tr");
    const cell = addCell(row, "Loading baggage...", "muted");
    cell.colSpan = hasActionsColumn ? 7 : 6;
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
        errorCell.colSpan = hasActionsColumn ? 7 : 6;
        list.replaceChildren(errorRow);
        showMessage(error.message, true);
    }
}

function formValues(form) {
    const values = Object.fromEntries(new FormData(form));
    values.booking_id = Number(values.booking_id);
    values.weight_kg = Number(values.weight_kg);
    values.baggage_type = values.baggage_type.toUpperCase();
    const tag = values.baggage_tag.trim().toUpperCase();
    if (tag) values.baggage_tag = tag;
    else delete values.baggage_tag;
    return values;
}

function initializeBookingSelects() {
    const submit = document.querySelector("#register-form button[type='submit']");
    if (submit) submit.disabled = !bookingOptions.some(booking => booking.status !== "CANCELLED");
}

document.querySelector("#filters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadBaggage();
});
document.querySelector("#refresh").addEventListener("click", () => loadBaggage());
document.querySelector("#status-filter").addEventListener("change", () => loadBaggage());

if (editActionTemplate) {
    document.querySelector("#register-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        try {
            await requestJson(`${api}/`, {
                method: "POST",
                body: JSON.stringify(formValues(form)),
            });
            form.reset();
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
                document.querySelector("#edit-booking-id").value = item.booking_id;
                document.querySelector("#edit-weight").value = item.weight_kg;
                document.querySelector("#edit-baggage-type").value = item.baggage_type;
                document.querySelector("#edit-baggage-tag").value = item.baggage_tag;
                editDialog.showModal();
            } else if (deleteButton && deleteActionTemplate && window.confirm("Delete this baggage record?")) {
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

async function initializeBaggage() {
    let referenceError = "";
    try {
        await loadBookingOptions();
        initializeBookingSelects();
    } catch (error) {
        referenceError = error.message;
        const createButton = document.querySelector("#register-form button[type='submit']");
        if (createButton) createButton.disabled = true;
    }
    await loadBaggage();
    if (referenceError) showMessage(referenceError, true);
}

initializeBaggage();
