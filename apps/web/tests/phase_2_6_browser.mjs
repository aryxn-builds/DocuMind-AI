// Local authenticated browser contract test. Auth, Storage, API and AI responses are fixtures.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHmac, randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const { chromium } = await import(pathToFileURL(path.join(process.env.DOCUMIND_PLAYWRIGHT, 'index.mjs')));

const web = 'http://127.0.0.1:48322';
const fixtureOrigin = 'http://127.0.0.1:48321';
const app = path.resolve(import.meta.dirname, '..');
const pdf = readFileSync(path.join(app, '../api/benchmarks/dataset/doc01_invoice_q1.pdf'));
const accounts = new Map();
const tokens = new Map();
const docs = new Map();
const conversations = new Map();
const evidence = [];
let listRequests = 0;
let ingestionAccepting = true;

function session(email) {
  const user = {
    id: randomUUID(), email, aud: 'authenticated', role: 'authenticated',
    app_metadata: {}, user_metadata: {}, created_at: new Date().toISOString(),
  };
  const now = Math.floor(Date.now() / 1000);
  const encode = value => Buffer.from(JSON.stringify(value)).toString('base64url');
  const payload = `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode({ exp: now + 3600, sub: user.id })}`;
  const signature = createHmac('sha256', 'browser-fixture-only').update(payload).digest('base64url');
  const token = `${payload}.${signature}`;
  tokens.set(token, user);
  return { access_token: token, refresh_token: randomUUID(), token_type: 'bearer', expires_in: 3600, user };
}

async function handler(req, res) {
  const url = new URL(req.url, fixtureOrigin);
  const parts = url.pathname.split('/').filter(Boolean);
  res.setHeader('Access-Control-Allow-Origin', web);
  res.setHeader('Access-Control-Allow-Headers', 'authorization, content-type, apikey, x-client-info');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS');
  const reply = (status, data, type = 'application/json') => {
    res.writeHead(status, { 'Content-Type': type });
    res.end(type === 'application/json' ? JSON.stringify(data) : data);
  };
  if (req.method === 'OPTIONS') return reply(204, null);
  const token = req.headers.authorization?.split(' ')[1];
  const user = tokens.get(token);
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const body = Buffer.concat(chunks);
  const json = () => JSON.parse(body.toString());
  if (url.pathname === '/auth/v1/token' && url.searchParams.get('grant_type') === 'password') {
    if (!accounts.has(json().email)) return reply(400, { message: 'Invalid fixture login' });
    return reply(200, accounts.get(json().email));
  }
  if (url.pathname === '/auth/v1/logout') {
    tokens.delete(token);
    return reply(204, null);
  }
  if (url.pathname === '/auth/v1/user') return reply(user ? 200 : 401, user || { code: 'session_not_found', msg: 'Session expired' });
  if (parts[0] === 'fixture-upload') return reply(body.length && docs.has(parts[1]) ? 200 : 404, {});
  if (parts[0] === 'fixture-pdf') return reply(200, pdf, 'application/pdf');
  if (!user) return reply(401, { detail: 'Authentication required' });

  const doc = docs.get(parts[3]);
  if (parts[2] === 'documents') {
    if (parts.length === 3) {
      listRequests += 1;
      return reply(200, { documents: [...docs.values()].filter(row => row.user_id === user.id && row.status !== 'pending'),
        next_cursor: null, ingestion_accepting: ingestionAccepting });
    }
    if (parts[3] === 'signed-url') {
      const id = randomUUID();
      docs.set(id, { id, user_id: user.id, original_filename: json().filename, status: 'pending',
        file_size_bytes: json().file_size_bytes, created_at: new Date().toISOString() });
      return reply(200, { document_id: id, file_path: id, signed_url: `${fixtureOrigin}/fixture-upload/${id}` });
    }
    if (parts[3] === 'register') {
      const current = docs.get(json().document_id);
      if (current?.user_id !== user.id) return reply(404, {});
      current.status = 'queued';
      return reply(201, { id: current.id, status: current.status });
    }
    if (doc?.user_id !== user.id) return reply(404, { detail: 'Document not found' });
    if (parts[4] === 'retry') {
      doc.status = 'queued';
      return reply(200, { id: doc.id, status: doc.status });
    }
    if (parts[4] === 'download-url') return reply(200, { url: `${fixtureOrigin}/fixture-pdf/${doc.id}` });
    if (req.method === 'DELETE') {
      docs.delete(doc.id);
      return reply(204, null);
    }
    return reply(200, doc);
  }
  if (parts[2] === 'conversations') {
    if (req.method === 'POST' && parts.length === 3) {
      const parent = docs.get(json().document_id);
      if (parent?.user_id !== user.id) return reply(404, {});
      const id = randomUUID();
      const conversation = { id, user_id: user.id, document_id: parent.id, title: json().title,
        document_filename: parent.original_filename, updated_at: new Date().toISOString(), messages: [] };
      conversations.set(id, conversation);
      return reply(200, conversation);
    }
    if (parts.length === 3) return reply(200, [...conversations.values()].filter(row => row.user_id === user.id));
    const conversation = conversations.get(parts[3]);
    if (conversation?.user_id !== user.id) return reply(404, {});
    if (parts[4] === 'messages') {
      const citation = { document_id: conversation.document_id, chunk_id: randomUUID(), page_number: 1, relevance_score: 1 };
      const answer = json().query === 'Synthetic second question' ? 'Second fixture answer.' : 'Synthetic streamed answer.';
      conversation.messages.push({ role: 'user', content: json().query }, { role: 'assistant', content: answer, citations: [citation] });
      const events = [{ type: 'chunk', content: answer }, { type: 'citations', citations: [citation] }];
      return reply(200, events.map(event => `data: ${JSON.stringify(event)}\n\n`).join('') + 'data: [DONE]\n\n', 'text/event-stream');
    }
    return reply(200, conversation);
  }
  return reply(404, { detail: 'Unknown synthetic route' });
}

async function run() {
  const auth = createServer((req, res) => {
    handler(req, res).catch(() => { res.statusCode = 500; res.end(); });
  });
  await new Promise((resolve, reject) => auth.once('error', reject).listen(48321, '127.0.0.1', resolve));
  const next = spawn(process.execPath, [
    path.join(app, 'node_modules/next/dist/bin/next'), 'start', '-H', '127.0.0.1', '-p', '48322',
  ], { cwd: app, env: process.env, stdio: 'ignore' });
  let browser;
  try {
    for (let attempt = 0; attempt < 30; attempt++) {
      try {
        if ((await fetch(web + '/login')).ok) break;
      } catch {}
      await new Promise(resolve => setTimeout(resolve, 500));
    }
    browser = await chromium.launch({
      executablePath: process.env.DOCUMIND_BROWSER_EXE,
      headless: true,
      args: ['--disable-background-networking', '--no-first-run'],
    });
    const login = async (email) => {
      accounts.set(email, session(email));
      const page = await browser.newPage();
      await page.route('**/*', route => new URL(route.request().url()).hostname === '127.0.0.1'
        ? route.continue() : route.abort());
      await page.goto(web + '/dashboard');
      await page.waitForURL('**/login');
      await page.locator('input[name=email]').fill(email);
      await page.locator('input[name=password]').fill('synthetic-password');
      await page.locator('button[type=submit]').click();
      await page.waitForURL('**/dashboard');
      return page;
    };
    const firstEmail = 'browser-owner@example.test';
    const owner = await login(firstEmail);
    evidence.push('redirect-and-login');
    await owner.locator('input[type=file]:enabled').waitFor({ state: 'attached' });
    await owner.locator('input[type=file]').setInputFiles({
      name: 'Synthetic browser.pdf', mimeType: 'application/pdf', buffer: pdf,
    });
    await owner.getByText('Queued for a worker').waitFor();
    const doc = [...docs.values()][0];
    await owner.reload();
    await owner.getByText('Queued for a worker').waitFor();
    doc.status = 'failed';
    await owner.getByText('Processing failed.', { exact: true }).waitFor();
    await owner.getByRole('button', { name: 'Retry' }).click();
    await owner.getByText('Queued for a worker').waitFor();
    doc.status = 'ready';
    await owner.getByRole('link', { name: 'Ask AI' }).waitFor();
    const expectedLists = listRequests;
    await new Promise(resolve => setTimeout(resolve, 4500));
    assert.equal(listRequests, expectedLists, 'Polling stops after ready');
    evidence.push('upload-register-refresh-failure-retry-ready-terminal-polling');
    ingestionAccepting = false;
    const failedDocumentId = randomUUID();
    docs.set(failedDocumentId, { ...doc, id: failedDocumentId, status: 'failed', original_filename: 'Failed fixture.pdf' });
    await owner.reload();
    await owner.getByText(/Document ingestion is temporarily unavailable/).waitFor();
    assert.equal(await owner.getByRole('button', { name: 'Upload Document' }).isDisabled(), true);
    await owner.getByText('Failed fixture.pdf', { exact: true }).waitFor();
    assert.equal(await owner.getByRole('button', { name: 'Retry', exact: true }).count(), 0);
    docs.delete(failedDocumentId);
    ingestionAccepting = true;
    evidence.push('disabled-ingestion-keeps-ready-documents');
    await owner.getByRole('link', { name: 'Ask AI' }).click();
    await owner.locator('object[type="application/pdf"]').waitFor();
    await owner.getByPlaceholder('Ask a question about this document...').fill('Synthetic question');
    await owner.getByTitle('Send question').click();
    await owner.getByText('Synthetic streamed answer.', { exact: true }).waitFor();
    await owner.getByText('p.1', { exact: true }).waitFor();
    const ownedChat = [...conversations.keys()][0];
    await owner.waitForURL(url => url.searchParams.get('conversation') === ownedChat);
    await owner.reload();
    await owner.getByText('Synthetic streamed answer.', { exact: true }).waitFor();
    evidence.push('pdf-preview-create-chat-stream-citation-refresh');
    await owner.getByTitle('New Chat', { exact: true }).click();
    await owner.waitForURL(url => !url.searchParams.has('conversation'));
    await owner.getByPlaceholder('Ask a question about this document...').fill('Synthetic second question');
    await owner.getByTitle('Send question').click();
    await owner.getByText('Second fixture answer.', { exact: true }).waitFor();
    await owner.getByRole('button', { name: /Synthetic question/ }).click();
    await owner.getByText('Synthetic streamed answer.', { exact: true }).waitFor();
    assert.equal(await owner.getByText('Second fixture answer.', { exact: true }).count(), 0);
    evidence.push('conversation-switch-keeps-histories-separate');
    const other = await login('browser-other@example.test');
    await other.goto(web + '/dashboard/documents/' + doc.id + '?conversation=' + ownedChat);
    await other.getByText('Failed to load preview').waitFor();
    assert.equal(await other.locator('object[type="application/pdf"]').count(), 0);
    assert.equal(await other.getByText(doc.original_filename, { exact: true }).count(), 0);
    assert.equal(await other.getByText('Synthetic streamed answer.', { exact: true }).count(), 0);
    evidence.push('foreign-document-and-conversation-not-rendered');
    await owner.goto(web + '/dashboard');
    owner.once('dialog', dialog => dialog.accept());
    await owner.getByTitle('Delete document').click();
    await owner.getByText(doc.original_filename, { exact: true }).waitFor({ state: 'detached' });
    await owner.getByRole('button', { name: 'Sign out' }).click();
    await owner.waitForURL('**/login');
    await owner.goto(web + '/dashboard');
    await owner.waitForURL('**/login');
    tokens.delete(accounts.get('browser-other@example.test').access_token);
    await other.goto(web + '/dashboard');
    await other.waitForURL('**/login');
    evidence.push('delete-logout-and-invalidated-session');
  } finally {
    console.log(JSON.stringify({ browser: 'Playwright local fixture', completed: evidence }));
    if (browser) await browser.close();
    next.kill();
    auth.close();
    auth.closeAllConnections();
  }
}

run().catch(error => {
  // Step names and timeout assertions only. No cookies or response bodies are recorded.
  console.error(error.message);
  process.exitCode = 1;
});
