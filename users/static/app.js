const isAdmin = document.body.dataset.admin === 'true';
const userSelect = document.querySelector('#user-select');
const form = document.querySelector('#account-form');
const notice = document.querySelector('#notice');

function csrfToken() {
    const cookie = document.cookie.split('; ').find((value) => value.startsWith('csrf_access_token='));
    return cookie ? decodeURIComponent(cookie.split('=').slice(1).join('=')) : '';
}

function showNotice(message, isError = false) {
    notice.textContent = message;
    notice.classList.toggle('error', isError);
}

function accountUrl() {
    return isAdmin && userSelect.value
        ? `/users/${userSelect.value}`
        : '/users/me';
}

async function readError(response) {
    const body = await response.json().catch(() => ({}));
    return body.error || 'Something went wrong. Please try again.';
}

async function loadAccount() {
    const response = await fetch(accountUrl());
    if (!response.ok) {
        showNotice(await readError(response), true);
        return;
    }
    const { user } = await response.json();
    form.elements.first_name.value = user.first_name;
    form.elements.last_name.value = user.last_name;
    form.elements.email.value = user.email;
}

async function loadUsers() {
    const response = await fetch('/users/api/users');
    if (!response.ok) {
        showNotice(await readError(response), true);
        return;
    }
    const { users } = await response.json();
    userSelect.replaceChildren(...users.map((user) => {
        const option = new Option(
            `${user.first_name} ${user.last_name} (${user.email})`,
            user.id,
        );
        return option;
    }));
    if (users.length) await loadAccount();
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
    showNotice('Your account details have been saved.');
});

document.querySelector('#delete-account').addEventListener('click', async () => {
    if (!window.confirm('Delete your account? This cannot be undone.')) return;
    const response = await fetch(accountUrl(), {
        method: 'DELETE',
        headers: { 'X-CSRF-TOKEN': csrfToken() },
    });
    if (!response.ok) {
        showNotice(await readError(response), true);
        return;
    }
    if (isAdmin) {
        await loadUsers();
        showNotice('The account has been deleted.');
    } else {
        window.location.href = '/auth/login';
    }
});

if (isAdmin) {
    userSelect.addEventListener('change', loadAccount);
    loadUsers();
} else {
    loadAccount();
}
