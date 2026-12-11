'use strict';

const docs = document.querySelector('#documents');
const status = document.querySelector('#status');
const endpoint = '/api/canary';
const states = new Map();
let poll;

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function url(action, params) {
  return `${endpoint}?${new URLSearchParams({action, ...params})}`;
}

async function call(action, params = {}, options = {}) {
  const result = await fetch(url(action, params), options);
  if (!result.ok) {
    const detail = (await result.json()).detail;
    throw new Error(typeof detail === 'string' ? detail : 'Canary operation unavailable.');
  }
  return result.json();
}

function button(label, operation) {
  const node = element('button', label);
  node.type = 'button';
  node.addEventListener('click', async () => {
    node.disabled = true;
    try {
      await operation();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      node.disabled = false;
    }
  });
  return node;
}

function render(row) {
  const item = element('li', '');
  item.append(element('strong', row.title), element('span', row.stage ? `${row.status} · ${row.stage}` : row.status));
  if (row.status === 'ready') {
    const question = element('input', '');
    question.placeholder = 'Ask about this document';
    question.setAttribute('aria-label', question.placeholder);
    item.append(question, button('Ask', async () => {
      await call('chat', {document: row.id}, {method: 'POST', body: question.value});
      await refresh();
    }));
  }
  if (row.answer) {
    item.append(element('p', row.answer.answer), element('blockquote', row.answer.quote));
    if (Number.isInteger(row.answer.page) && row.answer.page > 0) {
      const citation = element('a', `Physical page ${row.answer.page}`);
      citation.href = `${url('preview', {document: row.id})}#page=${row.answer.page}`;
      item.append(citation);
    }
  }
  if (['uploading', 'queued', 'processing'].includes(row.status)) {
    item.append(button('Cancel', async () => {
      await call('cancel', {document: row.id}, {method: 'POST'});
      await refresh();
    }));
  }
  item.append(button('Delete', async () => {
    await call('delete', {document: row.id}, {method: 'POST'});
    await refresh();
  }));
  return item;
}

async function refresh() {
  clearTimeout(poll);
  try {
    const rows = await call('list');
    const ids = new Set();
    for (const row of rows) {
      ids.add(row.id);
      const before = states.get(row.id);
      const version = JSON.stringify(row);
      if (before?.version === version) continue;
      const item = render(row);
      if (before) before.item.replaceWith(item);
      else docs.append(item);
      states.set(row.id, {version, item});
    }
    for (const [id, state] of states) {
      if (!ids.has(id)) {
        state.item.remove();
        states.delete(id);
      }
    }
    if (rows.some(row => ['uploading', 'queued', 'processing'].includes(row.status))) poll = setTimeout(refresh, 3000);
  } catch (error) {
    status.textContent = error.message;
  }
}

document.querySelector('#upload').addEventListener('submit', async event => {
  event.preventDefault();
  const input = document.querySelector('#file');
  const file = input.files[0];
  const submit = event.currentTarget.querySelector('button');
  const mime = file.name.toLowerCase().endsWith('.docx')
    ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' : 'application/pdf';
  submit.disabled = true;
  try {
    await call('upload', {}, {method: 'POST', body: file, headers: {
      'Content-Type': mime, 'X-DocuMind-Title': encodeURIComponent(file.name),
    }});
    status.textContent = 'Upload queued.';
    input.value = '';
    await refresh();
  } catch (error) {
    status.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

void refresh();
