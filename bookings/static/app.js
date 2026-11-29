const bookingsUrl = "/bookings/";
const flightsUrl = "/flights/?per_page=100";
const passengerList = document.querySelector("#passenger-list");
const passengerTemplate = document.querySelector("#passenger-template");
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
    passengerList.querySelectorAll("[data-flight-select]").forEach((select) => {
        const selected = new Set(Array.from(select.selectedOptions, (option) => option.value));
        select.replaceChildren();
        if (!availableFlights.length) {
            const option = document.createElement("option");
            option.textContent = "No upcoming flights are available.";
            option.disabled = true;
            select.append(option);
            select.disabled = true;
            return;
        }

        availableFlights.forEach((flight) => {
            const option = document.createElement("option");
            option.value = String(flight.id);
            option.textContent = flightLabel(flight);
            option.selected = selected.has(option.value);
            select.append(option);
        });
        select.disabled = false;
    });
    submitButton.disabled = availableFlights.length === 0;
}

function addPassenger() {
    passengerList.append(passengerTemplate.content.cloneNode(true));
    updatePassengerControls();
    updateFlightOptions();
}

function updatePassengerControls() {
    const cards = passengerList.querySelectorAll(".passenger-card");
    cards.forEach((card, index) => {
        card.querySelector("[data-passenger-title]").textContent = `Passenger ${index + 1}`;
        card.querySelector(".remove-passenger").hidden = cards.length === 1;
    });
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
    const passengersSection = document.createElement("section");
    const passengersHeading = document.createElement("h3");

    card.className = "booking-card";
    header.className = "booking-heading";
    reference.className = "booking-reference";
    reference.textContent = booking.booking_reference;
    status.className = `status${booking.status === "CANCELLED" ? " cancelled" : ""}`;
    status.textContent = booking.status;
    header.append(reference, status);
    meta.className = "booking-meta";
    appendMeta(meta, "Booked", formatBookingDate(booking.booking_date));
    appendMeta(meta, "Passengers", String(booking.number_of_passengers));
    appendMeta(meta, "Total price", booking.total_price);

    passengersSection.className = "booking-passengers";
    passengersHeading.textContent = "Passengers and flights";
    passengersSection.append(passengersHeading);
    booking.passengers.forEach((passenger) => {
        const passengerElement = document.createElement("div");
        const name = document.createElement("p");
        const flights = document.createElement("p");
        passengerElement.className = "passenger-summary";
        name.className = "passenger-name";
        name.textContent = `${passenger.first_name} ${passenger.last_name}`;
        if (passenger.email) name.textContent += ` | ${passenger.email}`;
        flights.className = "passenger-flights";
        flights.textContent = passenger.flights.map((flight) => {
            const checkIn = flight.check_in;
            return checkIn
                ? `Flight ${flight.flight_id} | Checked in${checkIn.seat_number ? ` | Seat ${checkIn.seat_number}` : ""}`
                : `Flight ${flight.flight_id} | Not checked in`;
        }).join(" ; ");
        passengerElement.append(name, flights);
        passengersSection.append(passengerElement);
    });

    card.append(header, meta, passengersSection);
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
    const totalPrice = document.querySelector("#total-price").value;
    const passengers = Array.from(passengerList.querySelectorAll(".passenger-card"), (card) => ({
        first_name: card.querySelector('[name="first_name"]').value.trim(),
        last_name: card.querySelector('[name="last_name"]').value.trim(),
        email: card.querySelector('[name="email"]').value.trim() || null,
        flight_ids: Array.from(
            card.querySelector("[data-flight-select]").selectedOptions,
            (option) => Number(option.value)
        ),
    }));
    return { passengers, total_price: totalPrice };
}

document.querySelector("#add-passenger").addEventListener("click", addPassenger);
document.querySelector("#refresh").addEventListener("click", () => loadBookings());

passengerList.addEventListener("click", (event) => {
    const button = event.target.closest(".remove-passenger");
    if (!button) return;
    button.closest(".passenger-card").remove();
    updatePassengerControls();
});

passengerList.append(passengerTemplate.content.cloneNode(true));
updatePassengerControls();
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
        passengerList.replaceChildren();
        addPassenger();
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
