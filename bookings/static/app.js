const bookingsUrl = "/bookings/";
const flightsUrl = "/flights/?per_page=100";
const isAdmin = document.body.dataset.admin === "true";
const flightSelect = document.querySelector("#flight-select");
const bookingList = document.querySelector("#booking-list");
const bookingCount = document.querySelector("#booking-count");
const message = document.querySelector("#message");
const flightNote = document.querySelector("#flight-note");
const submitButton = document.querySelector("#submit-booking");
let availableFlights = [];
let flightDetailsById = new Map();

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
    return `Flight ${flight.flight_number} (ID ${flight.id}) | ${flight.departure_airport} to ${flight.arrival_airport} | ${date} | ${flight.status}`;
}

function updateFlightOptions() {
    const selected = flightSelect.value;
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

    const placeholder = new Option("Select a flight", "", true, true);
    placeholder.disabled = true;
    flightSelect.append(placeholder);
    availableFlights.forEach((flight) => {
        const option = document.createElement("option");
        option.value = String(flight.id);
        option.textContent = flightLabel(flight);
        flightSelect.append(option);
    });
    flightSelect.value = availableFlights.some((flight) => String(flight.id) === selected) ? selected : "";
    flightSelect.disabled = false;
    submitButton.disabled = !flightSelect.value;
}

async function loadFlights() {
    try {
        const flights = await requestJson(flightsUrl);
        if (!Array.isArray(flights)) throw new Error("The flight list response was invalid.");
        flightDetailsById = new Map(flights.map((flight) => [String(flight.id), flight]));
        if (isAdmin) return;

        const now = Date.now();
        availableFlights = flights.filter((flight) => {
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
        if (isAdmin) throw error;
        flightNote.textContent = error.message;
        flightNote.classList.add("error");
    }
}

function formatBookingDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function formatPrice(booking) {
    return new Intl.NumberFormat("en-GB", {
        style: "currency",
        currency: booking.currency,
    }).format(Number(booking.total_price));
}

function flightDetailsLabel(flightId, flight) {
    if (!flight) return `Flight ID ${flightId} (details unavailable)`;
    return `Flight ${flight.flight_number} (ID ${flight.id}) | ${flight.departure_airport} to ${flight.arrival_airport} | Departs ${formatBookingDate(flight.departure_time)} | Arrives ${formatBookingDate(flight.arrival_time)} | ${flight.status}`;
}

function appendMeta(container, label, value, className = "") {
    const item = document.createElement("div");
    if (className) item.className = className;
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
    const flightMeta = document.createElement("dl");
    const details = document.createElement("div");

    card.className = "booking-card";
    header.className = "booking-heading";
    reference.className = "booking-reference";
    reference.textContent = booking.booking_reference;
    status.className = `status${booking.status === "CANCELLED" ? " cancelled" : ""}`;
    status.textContent = booking.status;
    header.append(reference, status);
    flightMeta.className = "booking-flights";
    const flightDetails = booking.flight_ids
        .map((flightId) => flightDetailsLabel(flightId, flightDetailsById.get(String(flightId))))
        .join("; ");
    appendMeta(flightMeta, "Flight details", flightDetails || "—");

    meta.className = "booking-meta";
    appendMeta(meta, "Booked", formatBookingDate(booking.booking_date));
    if (isAdmin) {
        const passenger = booking.passenger;
        const passengerName = passenger?.name || `Account ${booking.user_id}`;
        const passengerEmail = passenger?.email ? ` | ${passenger.email}` : "";
        appendMeta(meta, "Passenger", `${passengerName} (account ${booking.user_id})${passengerEmail}`);
    }
    appendMeta(meta, "Passengers", String(booking.passengers));
    appendMeta(meta, "Total price", formatPrice(booking));
    details.className = "booking-details";
    details.append(meta);
    if (booking.status !== "CANCELLED") {
        const actions = document.createElement("div");
        const cancel = document.createElement("button");
        actions.className = "booking-actions";
        cancel.className = "danger";
        cancel.dataset.cancelId = booking.id;
        cancel.textContent = "Cancel booking";
        actions.append(cancel);
        details.append(actions);
    }
    card.append(header, flightMeta, details);
    return card;
}

function renderBookings(bookings) {
    bookingCount.textContent = bookings.length;
    bookingList.replaceChildren();
    if (!bookings.length) {
        const empty = document.createElement("p");
        empty.className = "empty-state muted";
        empty.textContent = isAdmin ? "No bookings found." : "You do not have any bookings yet.";
        bookingList.append(empty);
        return;
    }
    bookings.forEach((booking) => bookingList.append(renderBooking(booking)));
}

async function loadBookings(successMessage = "") {
    bookingList.setAttribute("aria-busy", "true");
    let flightDetailsError = "";
    try {
        try {
            await flightDetailsReady;
        } catch (error) {
            flightDetailsError = `Flight details could not be loaded: ${error.message}`;
        }
        const result = await requestJson(bookingsUrl);
        if (!Array.isArray(result.bookings)) throw new Error("The booking list response was invalid.");
        renderBookings(result.bookings);
        showMessage(flightDetailsError || successMessage, Boolean(flightDetailsError));
    } catch (error) {
        showMessage(error.message, true);
        bookingList.replaceChildren();
    } finally {
        bookingList.removeAttribute("aria-busy");
    }
}

function bookingPayload() {
    const flightId = Number(flightSelect.value);
    return {
        passengers: Number(document.querySelector("#passengers").value),
        flight_ids: flightId ? [flightId] : [],
    };
}

document.querySelector("#refresh").addEventListener("click", () => loadBookings());

const flightDetailsReady = loadFlights();
loadBookings();
flightSelect?.addEventListener("change", () => {
    submitButton.disabled = !flightSelect.value;
});

if (!isAdmin) {
    document.querySelector("#booking-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        submitButton.disabled = true;
        try {
            await requestJson(bookingsUrl, {
                method: "POST",
                body: JSON.stringify(bookingPayload()),
            });
            form.reset();
            await loadBookings("Booking created.");
        } catch (error) {
            showMessage(error.message, true);
        } finally {
            submitButton.disabled = availableFlights.length === 0 || !flightSelect.value;
        }
    });
}

bookingList.addEventListener("click", async (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const button = target.closest("[data-cancel-id]");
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
