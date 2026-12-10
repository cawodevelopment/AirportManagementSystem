const bookingsUrl = "/bookings/";
const flightsUrl = "/flights/?per_page=100";
const flightSelect = document.querySelector("#flight-select");
const bookingList = document.querySelector("#booking-list");
const bookingCount = document.querySelector("#booking-count");
const message = document.querySelector("#message");
const flightNote = document.querySelector("#flight-note");
const submitButton = document.querySelector("#submit-booking");
let availableFlights = [];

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
    headers.set("Accept", "application/json");
    const method = options.method || "GET";
    if (options.body) headers.set("Content-Type", "application/json");
    if (["POST", "DELETE"].includes(method)) {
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

function flightLabel(flight) {
    const departure = new Date(flight.departure_time);
    const date = Number.isNaN(departure.getTime()) ? flight.departure_time : departure.toLocaleString();
    return `${flight.flight_number} | ${flight.departure_airport} to ${flight.arrival_airport} | ${date} | ${flight.status}`;
}

function updateFlightOptions() {
    const selected = new Set(Array.from(flightSelect.selectedOptions, (option) => option.value));
    flightSelect.replaceChildren();
    if (!availableFlights.length) {
        const option = document.createElement("option");
        option.textContent = "No upcoming flights are available.";
        option.disabled = true;
        flightSelect.append(option);
        flightSelect.disabled = true;
        submitButton.disabled = true;
        return;
    }

    availableFlights.forEach((flight) => {
        const option = document.createElement("option");
        option.value = String(flight.id);
        option.textContent = flightLabel(flight);
        option.selected = selected.has(option.value);
        flightSelect.append(option);
    });
    flightSelect.disabled = false;
    submitButton.disabled = false;
}

async function loadFlights() {
    try {
        const result = await requestJson(flightsUrl);
        if (!Array.isArray(result.items)) throw new Error("The flight list response was invalid.");
        const now = Date.now();
        availableFlights = result.items.filter((flight) => {
            const departure = new Date(flight.departure_time);
            return (
                ["scheduled", "delayed"].includes(flight.status) &&
                !Number.isNaN(departure.getTime()) &&
                departure.getTime() > now
            );
        });
        updateFlightOptions();
        flightNote.textContent = availableFlights.length
            ? `${availableFlights.length} upcoming flights available.`
            : "There are no upcoming flights available to book.";
        flightNote.classList.remove("error");
    } catch (error) {
        flightNote.textContent = error.message;
        flightNote.classList.add("error");
    }
}

function formatBookingDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function appendMeta(container, label, value) {
    const item = document.createElement("div");
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label;
    detail.textContent = value;
    item.append(term, detail);
    container.append(item);
}

function renderBooking(booking) {
    const card = document.createElement("article");
    const header = document.createElement("header");
    const reference = document.createElement("h3");
    const status = document.createElement("span");
    const meta = document.createElement("dl");
    const flightsSection = document.createElement("section");
    const flightsHeading = document.createElement("h3");
    const flightsSummary = document.createElement("p");

    card.className = "booking-card";
    header.className = "booking-heading";
    reference.className = "booking-reference";
    reference.textContent = booking.booking_reference;
    status.className = `status${booking.status === "CANCELLED" ? " cancelled" : ""}`;
    status.textContent = booking.status;
    header.append(reference, status);
    meta.className = "booking-meta";
    appendMeta(meta, "Booked", formatBookingDate(booking.booking_date));
    appendMeta(meta, "Passengers", String(booking.passengers));
    appendMeta(meta, "Total price", booking.total_price);

    flightsSection.className = "booking-flights";
    flightsHeading.textContent = "Flights";
    flightsSummary.textContent = booking.flight_ids.map((flightId) => `Flight ${flightId}`).join(" ; ");
    flightsSection.append(flightsHeading, flightsSummary);

    card.append(header, meta, flightsSection);
    if (booking.status !== "CANCELLED") {
        const actions = document.createElement("div");
        const cancel = document.createElement("button");
        actions.className = "booking-actions";
        cancel.className = "danger";
        cancel.dataset.cancelId = booking.id;
        cancel.textContent = "Cancel booking";
        actions.append(cancel);
        card.append(actions);
    }
    return card;
}

function renderBookings(bookings) {
    bookingCount.textContent = bookings.length;
    bookingList.replaceChildren();
    if (!bookings.length) {
        const empty = document.createElement("p");
        empty.className = "empty-state muted";
        empty.textContent = "You do not have any bookings yet.";
        bookingList.append(empty);
        return;
    }
    bookings.forEach((booking) => bookingList.append(renderBooking(booking)));
}

async function loadBookings(successMessage = "") {
    bookingList.setAttribute("aria-busy", "true");
    try {
        const result = await requestJson(bookingsUrl);
        if (!Array.isArray(result.bookings)) throw new Error("The booking list response was invalid.");
        renderBookings(result.bookings);
        showMessage(successMessage);
    } catch (error) {
        showMessage(error.message, true);
        bookingList.replaceChildren();
    } finally {
        bookingList.removeAttribute("aria-busy");
    }
}

function bookingPayload() {
    return {
        passengers: Number(document.querySelector("#passengers").value),
        flight_ids: Array.from(flightSelect.selectedOptions, (option) => Number(option.value)),
        total_price: document.querySelector("#total-price").value,
    };
}

document.querySelector("#refresh").addEventListener("click", () => loadBookings());

loadFlights();
loadBookings();

document.querySelector("#booking-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    submitButton.disabled = true;
    try {
        await requestJson(bookingsUrl, {
            method: "POST",
            body: JSON.stringify(bookingPayload()),
        });
        event.currentTarget.reset();
        await loadBookings("Booking created.");
    } catch (error) {
        showMessage(error.message, true);
    } finally {
        submitButton.disabled = availableFlights.length === 0;
    }
});

bookingList.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-cancel-id]");
    if (!button || !window.confirm("Cancel this booking?")) return;
    button.disabled = true;
    try {
        await requestJson(`${bookingsUrl}${encodeURIComponent(button.dataset.cancelId)}`, {
            method: "DELETE",
        });
        await loadBookings("Booking cancelled.");
    } catch (error) {
        showMessage(error.message, true);
        button.disabled = false;
    }
});
