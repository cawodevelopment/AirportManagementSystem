const isAdmin = document.body.dataset.admin === 'true';
const userList = document.querySelector('#user-list');
const form = document.querySelector('#account-form');
const notice = document.querySelector('#notice');
let selectedUserId = null;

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

async function readError(response) {
    const body = await response.json().catch(() => ({}));
    return body.error || 'Something went wrong. Please try again.';
}

async function loadAccount(userId) {
    if (isAdmin) selectedUserId = userId;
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
    form.hidden = false;
    if (isAdmin) {
        document.querySelector('#account-title').textContent =
            `Manage ${user.first_name} ${user.last_name}`;
        form.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
}

async function loadUsers() {
    const response = await fetch('/users/api/users');
    if (!response.ok) {
        userList.innerHTML = '<tr><td colspan="4">Unable to load users.</td></tr>';
        showNotice(await readError(response), true);
        return;
    }
    const { users } = await response.json();
    if (!users.length) {
        userList.innerHTML = '<tr><td colspan="4">No other user accounts.</td></tr>';
        return;
    }
    userList.replaceChildren(...users.map((user) => {
        const row = document.createElement('tr');
        for (const value of [
            `${user.first_name} ${user.last_name}`,
            user.email,
            user.role,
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
    const payload = Object.fromEntries(new FormData(form));
    if (!payload.password) delete payload.password;
    const response = await fetch(accountUrl(), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-TOKEN': csrfToken() },
        body: JSON.stringify(payload),
    });
    if (!response.ok) {
        showNotice(await readError(response), true);
        return;
    }
    form.elements.password.value = '';
    showNotice(isAdmin ? 'User details have been saved.' : 'Your account details have been saved.');
    if (isAdmin) await loadUsers();
});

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

if (isAdmin) {
    loadUsers();
} else {
    loadAccount();
}

document.querySelector('#cancel-edit')?.addEventListener('click', () => {
    selectedUserId = null;
    form.hidden = true;
    showNotice('');
});
