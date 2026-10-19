const apiBase = '/documents';
const list = document.querySelector('#document-list');
const emptyState = document.querySelector('#empty-state');
const count = document.querySelector('#document-count');
const notice = document.querySelector('#notice');
const filter = document.querySelector('#category-filter');
const uploadDialog = document.querySelector('#upload-dialog');
const editDialog = document.querySelector('#edit-dialog');

function csrfToken() { return document.cookie.split('; ').find((row) => row.startsWith('csrf_access_token='))?.split('=')[1]; }
function showNotice(message, isError = false) { notice.textContent = message; notice.classList.toggle('error', isError); }
function formatDate(value) { return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(new Date(value)); }
function formatSize(bytes) { return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`; }
async function responseError(response) { try { const body = await response.json(); return body.message || body.error || 'The request could not be completed.'; } catch { return 'The request could not be completed.'; } }

async function loadDocuments() {
    const query = filter.value ? `?category=${encodeURIComponent(filter.value)}` : '';
    try { const response = await fetch(`${apiBase}${query}`, { credentials: 'include' }); if (!response.ok) throw new Error(await responseError(response)); renderDocuments(await response.json()); }
    catch (error) { showNotice(error.message, true); }
}
function escapeHtml(value) { const element = document.createElement('span'); element.textContent = value ?? ''; return element.innerHTML; }
function renderDocuments(documents) {
    count.textContent = documents.length; list.replaceChildren(); emptyState.hidden = documents.length !== 0;
    documents.forEach((record) => { const card = document.createElement('article'); card.className = 'document-card'; card.innerHTML = `<div><a class="document-name" href="${apiBase}/${record.id}" target="_blank" rel="noopener">${escapeHtml(record.original_filename)}</a><div class="document-meta">${formatSize(record.file_size)} · ${formatDate(record.created_at)}${record.description ? ` · ${escapeHtml(record.description)}` : ''}</div></div><span class="category-tag">${escapeHtml(record.category)}</span><div class="card-actions"><button class="text-button" data-edit="${record.id}" type="button">Edit</button><button class="text-button" data-delete="${record.id}" type="button">Delete</button></div>`; list.append(card); });
}
async function uploadDocument(event) { event.preventDefault(); const response = await fetch(apiBase, { method: 'POST', body: new FormData(event.target), credentials: 'include', headers: { 'X-CSRF-TOKEN': csrfToken() || '' } }); if (!response.ok) throw new Error(await responseError(response)); uploadDialog.close(); event.target.reset(); showNotice('Document uploaded.'); await loadDocuments(); }
async function saveDocument(event) { event.preventDefault(); const id = document.querySelector('#edit-id').value; const response = await fetch(`${apiBase}/${id}`, { method: 'PUT', credentials: 'include', headers: { 'Content-Type': 'application/json', 'X-CSRF-TOKEN': csrfToken() || '' }, body: JSON.stringify({ category: document.querySelector('#edit-category').value, description: document.querySelector('#edit-description').value }) }); if (!response.ok) throw new Error(await responseError(response)); editDialog.close(); showNotice('Document updated.'); await loadDocuments(); }
async function deleteDocument(id) { if (!window.confirm('Delete this document?')) return; const response = await fetch(`${apiBase}/${id}`, { method: 'DELETE', credentials: 'include', headers: { 'X-CSRF-TOKEN': csrfToken() || '' } }); if (!response.ok) throw new Error(await responseError(response)); showNotice('Document deleted.'); await loadDocuments(); }

list.addEventListener('click', async (event) => { const editButton = event.target.closest('[data-edit]'); const deleteButton = event.target.closest('[data-delete]'); try { if (deleteButton) await deleteDocument(deleteButton.dataset.delete); if (editButton) { const response = await fetch(`${apiBase}/${editButton.dataset.edit}`, { credentials: 'include' }); if (!response.ok) throw new Error(await responseError(response)); const record = await response.json(); document.querySelector('#edit-id').value = record.id; document.querySelector('#edit-category').value = record.category; document.querySelector('#edit-description').value = record.description || ''; editDialog.showModal(); } } catch (error) { showNotice(error.message, true); } });
document.querySelector('#upload-form').addEventListener('submit', (event) => uploadDocument(event).catch((error) => showNotice(error.message, true)));
document.querySelector('#edit-form').addEventListener('submit', (event) => saveDocument(event).catch((error) => showNotice(error.message, true)));
filter.addEventListener('change', loadDocuments); document.querySelector('#open-upload').addEventListener('click', () => uploadDialog.showModal()); document.querySelector('#empty-upload').addEventListener('click', () => uploadDialog.showModal()); document.querySelector('#close-upload').addEventListener('click', () => uploadDialog.close()); document.querySelector('#cancel-upload').addEventListener('click', () => uploadDialog.close()); document.querySelector('#close-edit').addEventListener('click', () => editDialog.close()); document.querySelector('#cancel-edit').addEventListener('click', () => editDialog.close()); loadDocuments();
