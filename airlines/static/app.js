const api = "/airlines";
const canModify = document.body.dataset.canModify === "true";
const list = document.querySelector("#airline-list");
const count = document.querySelector("#airline-count");
const message = document.querySelector("#message");
const editDialog = document.querySelector("#edit-dialog");
let airlines = [];

function showMessage(text, isError = false) {
    message.textContent = text;
    message.classList.toggle("error", isError);
}

function csrfToken() {
    const cookie = document.cookie.split("; ").find((item) => item.startsWith("csrf_access_token="));
    return cookie ? decodeURIComponent(cookie.split("=").slice(1).join("=")) : "";
}

async function requestJson(url, options = {}) {
    const headers = new Headers(options.headers || {});
    const method = options.method || "GET";
    if (options.body) headers.set("Content-Type", "application/json");
    if (["POST", "PUT", "DELETE"].includes(method)) {
        headers.set("X-CSRF-TOKEN", csrfToken());
    }

    const response = await fetch(url, {
        ...options,
        headers,
        credentials: "same-origin",
    });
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

function renderAirlines(records) {
    count.textContent = records.length;
    list.replaceChildren();

    if (!records.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = canModify ? 7 : 6;
        cell.className = "muted";
        cell.textContent = "No airlines found.";
        row.append(cell);
        list.append(row);
        return;
    }

    records.forEach((airline) => {
        const row = document.createElement("tr");
        const name = document.createElement("td");
        const iataCode = document.createElement("td");
        const icaoCode = document.createElement("td");
        const country = document.createElement("td");
        const website = document.createElement("td");
        const createdAt = document.createElement("td");
        name.textContent = airline.name;
        iataCode.textContent = airline.iata_code;
        icaoCode.textContent = airline.icao_code || "";
        country.textContent = airline.country || "";
        website.textContent = airline.website || "";
        createdAt.textContent = airline.created_at
            ? new Date(airline.created_at).toLocaleString()
            : "";
        row.append(name, iataCode, icaoCode, country, website, createdAt);

        if (canModify) {
            const actions = document.createElement("td");
            const buttons = document.createElement("div");
            const edit = document.createElement("button");
            const remove = document.createElement("button");
            buttons.className = "actions";
            edit.className = "secondary";
            edit.dataset.editId = airline.id;
            edit.textContent = "Edit";
            remove.className = "danger";
            remove.dataset.removeId = airline.id;
            remove.textContent = "Remove";
            buttons.append(edit, remove);
            actions.append(buttons);
            row.append(actions);
        }
        list.append(row);
    });
}

async function loadAirlines(successMessage = "") {
    list.innerHTML = `<tr><td colspan="${canModify ? 7 : 6}" class="muted">Loading airlines...</td></tr>`;
    try {
        const result = await requestJson(`${api}/`);
        if (!Array.isArray(result.airlines)) {
            throw new Error("The airline list response was invalid.");
        }
        airlines = result.airlines;
        renderAirlines(airlines);
        showMessage(successMessage);
    } catch (error) {
        showMessage(error.message, true);
        list.replaceChildren();
    }
}

function formValues(form) {
    const values = Object.fromEntries(new FormData(form));
    values.name = values.name.trim();
    values.iata_code = values.iata_code.trim().toUpperCase();
    values.icao_code = values.icao_code.trim().toUpperCase();
    values.country = values.country.trim();
    values.website = values.website.trim() || null;
    return values;
}

document.querySelector("#refresh").addEventListener("click", () => loadAirlines());

if (canModify) {
    document.querySelector("#airline-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        try {
            await requestJson(`${api}/`, {
                method: "POST",
                body: JSON.stringify(formValues(form)),
            });
            form.reset();
            await loadAirlines("Airline added.");
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    list.addEventListener("click", async (event) => {
        const editButton = event.target.closest("[data-edit-id]");
        const removeButton = event.target.closest("[data-remove-id]");
        try {
            if (editButton) {
                const airline = airlines.find((record) => String(record.id) === editButton.dataset.editId);
                if (!airline) throw new Error("Airline is no longer available. Refresh and try again.");
                document.querySelector("#edit-id").value = airline.id;
                document.querySelector("#edit-name").value = airline.name;
                document.querySelector("#edit-iata").value = airline.iata_code;
                document.querySelector("#edit-icao").value = airline.icao_code || "";
                document.querySelector("#edit-country").value = airline.country || "";
                document.querySelector("#edit-website").value = airline.website || "";
                editDialog.showModal();
            } else if (removeButton && window.confirm("Remove this airline?")) {
                await requestJson(`${api}/${encodeURIComponent(removeButton.dataset.removeId)}`, {
                    method: "DELETE",
                });
                await loadAirlines("Airline removed.");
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
            await loadAirlines("Airline updated.");
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    document.querySelector("#close-edit").addEventListener("click", () => editDialog.close());
    document.querySelector("#cancel-edit").addEventListener("click", () => editDialog.close());
}

loadAirlines();
