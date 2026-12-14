const isAdmin = document.body.dataset.admin === 'true';
const userList = document.querySelector('#user-list');
const form = document.querySelector('#account-form');
const notice = document.querySelector('#notice');
const roleSelect = document.querySelector('#role');
const airlineSelect = document.querySelector('#airline-id');
const createForm = document.querySelector('#create-account-form');
const createRoleSelect = document.querySelector('#create-role');
const createAirlineSelect = document.querySelector('#create-airline-id');
let selectedUserId = null;
let airlinesById = new Map();
let airlineOptionsAvailable = !isAdmin;

function csrfToken() {
    const cookie = document.cookie.split('; ').find((value) => value.startsWith('csrf_access_token='));
    return cookie ? decodeURIComponent(cookie.split('=').slice(1).join('=')) : '';
}

function showNotice(message, isError = false) {
    notice.textContent = message;
    notice.classList.toggle('error', isError);
}

function accountUrl() {
    return isAdmin
        ? `/users/${encodeURIComponent(selectedUserId)}`
        : '/users/me';
}

async function loadAirlineOptions() {
    const response = await fetch('/airlines/', { headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error(await readError(response));
    const { airlines } = await response.json();
    if (!Array.isArray(airlines)) throw new Error('The airline list response was invalid.');

    airlinesById = new Map(airlines.map((airline) => [String(airline.id), airline.name]));
    airlineSelect.replaceChildren(new Option('No airline assignment', ''));
    for (const airline of airlines) {
        airlineSelect.add(new Option(`${airline.name} (ID ${airline.id})`, String(airline.id)));
        if (createAirlineSelect) {
            createAirlineSelect.add(new Option(`${airline.name} (ID ${airline.id})`, String(airline.id)));
        }
    }
    airlineOptionsAvailable = true;
}

function updateAirlineField() {
    if (!isAdmin) return;
    const canAssign = airlineOptionsAvailable && ['AIRLINE_STAFF', 'PILOT'].includes(roleSelect.value);
    airlineSelect.disabled = !canAssign;
}

function updateCreateAirlineField() {
    if (!createAirlineSelect) return;
    const canAssign = airlineOptionsAvailable && ['AIRLINE_STAFF', 'PILOT'].includes(createRoleSelect.value);
    createAirlineSelect.disabled = !canAssign;
    if (!canAssign) createAirlineSelect.value = '';
}

async function readError(response) {
    const body = await response.json().catch(() => ({}));
    return body.error || 'Something went wrong. Please try again.';
}

async function loadAccount(userId) {
    if (isAdmin) selectedUserId = userId;
    if (isAdmin) await airlineOptionsReady;
    const response = await fetch(accountUrl());
    if (!response.ok) {
        showNotice(await readError(response), true);
        return;
    }
    const { user } = await response.json();
    form.elements.first_name.value = user.first_name;
    form.elements.last_name.value = user.last_name;
    form.elements.email.value = user.email;
    form.elements.password.value = '';
    if (isAdmin) {
        roleSelect.value = user.role;
        updateAirlineField();
        airlineSelect.value = user.airline_id == null ? '' : String(user.airline_id);
    }
    form.hidden = false;
    if (isAdmin) {
        document.querySelector('#account-title').textContent =
            `Manage ${user.first_name} ${user.last_name}`;
        form.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
}

async function loadUsers() {
    await airlineOptionsReady;
    const response = await fetch('/users/api/users');
    if (!response.ok) {
        userList.innerHTML = '<tr><td colspan="5">Unable to load users.</td></tr>';
        showNotice(await readError(response), true);
        return;
    }
    const { users } = await response.json();
    if (!users.length) {
        userList.innerHTML = '<tr><td colspan="5">No other user accounts.</td></tr>';
        return;
    }
    userList.replaceChildren(...users.map((user) => {
        const row = document.createElement('tr');
        for (const value of [
            `${user.first_name} ${user.last_name}`,
            user.email,
            user.role,
            user.airline_id == null
                ? '—'
                : `${airlinesById.get(String(user.airline_id)) || 'Airline'} (ID ${user.airline_id})`,
        ]) {
            const cell = document.createElement('td');
            cell.textContent = value;
            row.append(cell);
        }
        const actions = document.createElement('td');
        const manageButton = document.createElement('button');
        manageButton.className = 'button button-dark button-small';
        manageButton.type = 'button';
        manageButton.textContent = 'Manage';
        manageButton.addEventListener('click', () => loadAccount(user.id));
        actions.append(manageButton);
        row.append(actions);
        return row;
    }));
}

form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (isAdmin && !airlineOptionsAvailable) {
        showNotice('Airline assignments could not be loaded. Refresh and try again.', true);
        return;
    }
    const payload = Object.fromEntries(new FormData(form));
    if (!payload.password) delete payload.password;
    if (isAdmin) {
        payload.role = roleSelect.value;
        payload.airline_id = ['AIRLINE_STAFF', 'PILOT'].includes(roleSelect.value) && airlineSelect.value
            ? Number(airlineSelect.value)
            : null;
    }
    const response = await fetch(accountUrl(), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-TOKEN': csrfToken() },
        body: JSON.stringify(payload),
    });
    if (!response.ok) {
        showNotice(await readError(response), true);
        return;
    }
    const { user } = await response.json();
    form.elements.password.value = '';
    if (isAdmin) {
        roleSelect.value = user.role;
        updateAirlineField();
        airlineSelect.value = user.airline_id == null ? '' : String(user.airline_id);
    }
    showNotice(isAdmin ? 'User details have been saved.' : 'Your account details have been saved.');
    if (isAdmin) await loadUsers();
});

if (isAdmin && createForm) {
    document.querySelector('#show-create-account').addEventListener('click', () => {
        createForm.hidden = false;
        updateCreateAirlineField();
        createForm.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });

    document.querySelector('#cancel-create-account').addEventListener('click', () => {
        createForm.reset();
        createForm.hidden = true;
        updateCreateAirlineField();
    });

    createRoleSelect.addEventListener('change', updateCreateAirlineField);

    createForm.addEventListener('submit', async (event) => {
        event.preventDefault();

        const payload = Object.fromEntries(new FormData(createForm));
        const airlineId = payload.airline_id;
        delete payload.airline_id;

        const response = await fetch('/users/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-TOKEN': csrfToken() },
            body: JSON.stringify(payload),
        });
        if (!response.ok) {
            showNotice(await readError(response), true);
            return;
        }

        const { user } = await response.json();
        if (airlineId && ['AIRLINE_STAFF', 'PILOT'].includes(payload.role)) {
            const assignmentResponse = await fetch('/users/airline', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-TOKEN': csrfToken() },
                body: JSON.stringify({
                    user_id: user.id,
                    airline_id: Number(airlineId),
                }),
            });
            if (!assignmentResponse.ok) {
                showNotice(await readError(assignmentResponse), true);
                await loadUsers();
                return;
            }
        }

        createForm.reset();
        createForm.hidden = true;
        updateCreateAirlineField();
        await loadUsers();
        showNotice('The account has been created.');
    });
}

document.querySelector('#delete-account').addEventListener('click', async () => {
    const confirmation = isAdmin
        ? 'Delete this user? This cannot be undone.'
        : 'Delete your account? This cannot be undone.';
    if (!window.confirm(confirmation)) return;
    const response = await fetch(accountUrl(), {
        method: 'DELETE',
        headers: { 'X-CSRF-TOKEN': csrfToken() },
    });
    if (!response.ok) {
        showNotice(await readError(response), true);
        return;
    }
    if (isAdmin) {
        selectedUserId = null;
        form.hidden = true;
        await loadUsers();
        showNotice('The user has been deleted.');
    } else {
        window.location.href = '/auth/login';
    }
});

const airlineOptionsReady = isAdmin
    ? loadAirlineOptions().catch((error) => {
        airlineSelect.disabled = true;
        airlineOptionsAvailable = false;
        showNotice(error.message, true);
    })
    : Promise.resolve();

if (isAdmin) {
    roleSelect.addEventListener('change', updateAirlineField);
    loadUsers();
} else {
    loadAccount();
}
