// Local authenticated browser contract. All services and mail tokens are fixtures.
// Build with local URLs on port 48321, a fixture Turnstile key, and signup enabled.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHmac, randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { profileWorkspace, fixtureDelay } from './workspace-performance.mjs';

const { chromium } = await import(pathToFileURL(path.join(process.env.DOCUMIND_PLAYWRIGHT, 'index.mjs')));

const web = 'http://127.0.0.1:48322';
const fixtureOrigin = 'http://127.0.0.1:48321';
const app = process.env.DOCUMIND_TEST_APP ?? path.resolve(import.meta.dirname, '..');
const pdf = readFileSync(path.join(app, 'public/demo/harbor-garden.pdf'));
const accounts = new Map();
const tokens = new Map();
const docs = new Map();
const conversations = new Map();
const throttledConversations = new Set();
const evidence = [];
const fixtureRequests = [];
let listRequests = 0;
let lastDepth;
let recovered = false;
let challengeFailures = 0;
const mail = new Map();
const inferenceGrants = new Map();
const transientReads = new Map();
const usedChallenges = new Set();
const signupAttempts = [];
let rejectFirstSignup;
let failNextReadiness = false;
let readinessRecovered = false;

function acceptChallenge(input) {
  const challenge = input.gotrue_meta_security?.captcha_token;
  if (!challenge?.startsWith('fixture-') || usedChallenges.has(challenge)) return false;
  usedChallenges.add(challenge);
  return true;
}

function session(email) {
  const user = {
    id: randomUUID(), email, aud: 'authenticated', role: 'authenticated',
    app_metadata: {}, user_metadata: {}, created_at: new Date().toISOString(),
    email_confirmed_at: new Date().toISOString(),
  };
  const now = Math.floor(Date.now() / 1000);
  const encode = value => Buffer.from(JSON.stringify(value)).toString('base64url');
  const payload = `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode({ exp: now + 3600, sub: user.id, session_id: randomUUID() })}`;
  const signature = createHmac('sha256', 'browser-fixture-only').update(payload).digest('base64url');
  const token = `${payload}.${signature}`;
  tokens.set(token, user);
  return { access_token: token, refresh_token: randomUUID(), token_type: 'bearer', expires_in: 3600, user };
}

async function handler(req, res) {
  const url = new URL(req.url, fixtureOrigin);
  if (process.env.DOCUMIND_PROFILE && req.method !== 'OPTIONS') {
    const start = performance.now();
    if (url.pathname === '/auth/v1/user') {
      res.once('finish', () => fixtureRequests.push({ kind: 'auth', ms: performance.now() - start }));
    }
    await fixtureDelay(url.pathname);
  }
  const parts = url.pathname.split('/').filter(Boolean);
  res.setHeader('Access-Control-Allow-Origin', web);
  res.setHeader('Access-Control-Allow-Headers', 'authorization, content-type, apikey, x-client-info, accept-profile, range, prefer');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS');
  res.setHeader('Access-Control-Expose-Headers', 'Retry-After');
  if (url.pathname.startsWith('/auth/v1/')) res.setHeader('X-Supabase-Api-Version', '2024-01-01');
  const reply = (status, data, type = 'application/json') => {
    res.writeHead(status, { 'Content-Type': type });
    res.end(type === 'application/json' ? JSON.stringify(data) : data);
  };
  if (req.method === 'OPTIONS') return reply(204, null);
  if (url.pathname === '/ready' && req.method === 'GET') {
    if (failNextReadiness) {
      failNextReadiness = false;
      return reply(503, { detail: 'Synthetic backend startup' });
    }
    readinessRecovered = true;
    return reply(200, { status: 'ready' });
  }
  const token = req.headers.authorization?.split(' ')[1];
  const user = tokens.get(token);
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const body = Buffer.concat(chunks);
  const json = () => JSON.parse(body.toString());
  if (url.pathname === '/auth/v1/token' && url.searchParams.get('grant_type') === 'password') {
    const input = json();
    if (!accounts.has(input.email) || !acceptChallenge(input)) return reply(400, { code: 'captcha_failed' });
    return reply(200, accounts.get(input.email));
  }
  if (url.pathname === '/auth/v1/logout') {
    tokens.delete(token);
    return reply(204, null);
  }
  if (['/auth/v1/signup', '/auth/v1/recover', '/auth/v1/resend'].includes(url.pathname)) {
    const input = json();
    const isSignup = url.pathname.endsWith('/signup');
    if (isSignup) signupAttempts.push(input.gotrue_meta_security?.captcha_token);
    if (!acceptChallenge(input)) return reply(400, { code: 'captcha_failed' });
    if (isSignup && signupAttempts.length === 1) {
      await new Promise(resolve => { rejectFirstSignup = resolve; });
      return reply(400, { code: 'captcha_failed' });
    }
    if (isSignup) accounts.set(input.email, session(input.email));
    if (!accounts.has(input.email)) return reply(400, { code: 'fixture_unknown_address' });
    mail.set(url.pathname.endsWith('/recover') ? 'recovery' : 'email', { token: randomUUID(), email: input.email });
    return reply(200, isSignup ? { ...accounts.get(input.email).user, email_confirmed_at: undefined } : {});
  }
  if (url.pathname === '/auth/v1/verify') {
    const input = json();
    const message = mail.get(input.type);
    if (!message || message.token !== input.token_hash) return reply(400, {code: 'otp_expired'});
    mail.delete(input.type);
    const verified = accounts.get(message.email);
    tokens.set(verified.access_token, verified.user);
    return reply(200, verified);
  }
  if (url.pathname === '/auth/v1/user') {
    if (!user) return reply(401, {code: 'session_not_found', msg: 'Session expired'});
    if (req.method === 'PUT') recovered = json().password === 'synthetic-new-password';
    return reply(200, user);
  }
  if (parts[0] === 'fixture-upload') return reply(body.length && docs.has(parts[1]) ? 200 : 404, {});
  if (parts[0] === 'fixture-pdf') return reply(200, pdf, 'application/pdf');
  if (!user) return reply(401, { detail: 'Authentication required' });
  const failedReads = transientReads.get(user.id);
  if (req.method === 'GET' && failedReads?.delete(url.pathname)) return reply(503, { detail: 'Synthetic transient failure' });

  if (url.pathname === '/api/v1/me/inference-authorization') {
    if (req.method === 'POST') {
      const input = json();
      if (input.version !== 'synthetic-policy') return reply(409, {});
      inferenceGrants.set(user.id, input.authorized);
    }
    const authorized = inferenceGrants.get(user.id) ?? true;
    return reply(200, { version: 'synthetic-policy', notice: 'Synthetic inference disclosure. ' + 'Only authorize documents that you may share for AI answers. '.repeat(8),
      eligible: true, authorized, can_revoke: authorized });
  }

  if (url.pathname === '/rest/v1/documents') {
    assert.equal(url.searchParams.get('user_id'), 'eq.' + user.id);
    listRequests++;
    return reply(200, [...docs.values()].filter(row => row.user_id === user.id));
  }
  const doc = docs.get(parts[3]);
  if (parts[2] === 'documents') {
    if (parts.length === 3) {
      return reply(200, { documents: [], next_cursor: null, ingestion_accepting: true });
    }
    if (parts[3] === 'signed-url') {
      const id = randomUUID();
      docs.set(id, { id, user_id: user.id, original_filename: json().filename, status: 'pending', file_type: 'application/pdf', page_count: 10,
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
      const { query, answer_depth, request_id } = json();
      if (inferenceGrants.get(user.id) === false) return reply(403, {});
      if (query === 'Synthetic quota denial') {
        res.setHeader('Retry-After', '2');
        return reply(429, {});
      }
      if (query === 'Synthetic throttled request' && !throttledConversations.has(conversation.id)) {
        throttledConversations.add(conversation.id);
        const event = { type: 'error', code: 'provider_rate_limit', retry_after: 2, error: 'Groq is rate limiting chat.' };
        return reply(200, `data: ${JSON.stringify(event)}\n\n`, 'text/event-stream');
      }
      lastDepth = answer_depth;
      if (query === 'Synthetic cancellation') {
        await new Promise(resolve => setTimeout(resolve, 2000));
        return reply(503, {});
      }
      const citation = { filename: 'Synthetic study', document_id: conversation.document_id, chunk_id: randomUUID(), page_number: 1, relevance_score: 1 };
      const answer = query === 'Synthetic second question' ? 'Second fixture answer.'
        : query === 'Synthetic throttled request' ? 'Retry succeeded. [Source: 1]' : 'Synthetic streamed answer. [Source: 1]';
      conversation.messages.push({ id: request_id, role: 'user', content: query },
        { id: randomUUID(), role: 'assistant', content: answer, citations: [citation] });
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
  ], { cwd: app, env: process.env, stdio: 'ignore', windowsHide: true });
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
    const browserErrors = [];
    const openPage = async (width, firstChallengeFails = false) => {
      const page = await browser.newPage({
        viewport: { width, height: 844 },
        locale: 'en-GB',
        timezoneId: 'America/Los_Angeles',
        permissions: ['clipboard-read', 'clipboard-write'],
      });
      page.on('pageerror', error => browserErrors.push(error.name));
      await page.route('**/*', route => {
        const host = new URL(route.request().url()).hostname;
        if (host === '127.0.0.1') return route.continue();
        if (host === 'challenges.cloudflare.com') return route.fulfill({
          contentType: 'text/javascript',
          body: `let renders = 0; window.turnstile = { render(_, options) {
            const attempt = ++renders;
            setTimeout(() => ${firstChallengeFails ? "attempt === 1 ? options['error-callback'](200500) : " : ""}options.callback('fixture-' + crypto.randomUUID()), 30);
            return String(attempt);
          }, remove() {} };`,
        });
        return route.abort();
      });
      return page;
    };
    const login = async (email, width) => {
      accounts.set(email, session(email));
      const page = await openPage(width, true);
      await page.goto(web + '/dashboard');
      await page.waitForURL('**/login');
      await page.locator('input[name=email]').fill(email);
      await page.locator('input[name=password]').fill('synthetic-password');
      await page.getByRole('alert').filter({hasText:'could not connect'}).waitFor();
      challengeFailures++;
      await page.locator('button[type=submit]').click();
      await page.waitForURL('**/dashboard');
      const started = performance.now();
      await page.getByRole('heading', {name: 'Your Documents'}).waitFor();
      const visibleMs = Math.round(performance.now() - started);
      console.log(JSON.stringify({ fixtureDashboardWidth: width, visibleAfterNavigationMs: visibleMs }));
      return page;
    };
    if (process.env.DOCUMIND_PROFILE) {
      await profileWorkspace({ login, accounts, docs, conversations, web, fixtureOrigin, fixtureRequests });
      return;
    }
    const visitor = await openPage(390);
    await visitor.goto(web + '/demo');
    await visitor.waitForURL(web + '/');
    assert.equal(await visitor.getByRole('link', { name: /preset demo/i }).count(), 0);
    await visitor.goto(web + '/dashboard');
    await visitor.waitForURL('**/login');
    await visitor.close();
    evidence.push('retired demo redirects home and dashboard requires authentication');
    const signup = await openPage(390);
    await signup.goto(web + '/signup');
    await signup.locator('input[name=fullName]').fill('Synthetic Canary');
    await signup.locator('input[name=email]').fill('browser+exact@example.test');
    await signup.locator('input[name=password]').fill('synthetic-password');
    const submitSignup = signup.getByRole('button', { name: 'Sign Up', exact: true });
    await signup.waitForFunction(() => !document.querySelector('button[type=submit]').disabled);
    await signup.clock.setFixedTime(Date.now() + 301_000);
    await submitSignup.click();
    assert.equal(signupAttempts.length, 0, 'An expired challenge must not be sent to Supabase');
    await submitSignup.click();
    await signup.getByRole('button', { name: 'Signing up...' }).waitFor();
    for (let wait = 0; !rejectFirstSignup && wait < 100; wait++) {
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert(rejectFirstSignup, 'Signup must reach Supabase with a valid fixture token');
    await signup.locator('form').evaluate(form => form.requestSubmit());
    assert.equal(signupAttempts.length, 1, 'Duplicate submit while pending must stay local');
    rejectFirstSignup();
    await signup.getByRole('alert').filter({ hasText: 'Verification was rejected' }).waitFor();
    assert.equal(await signup.locator('input[name=fullName]').inputValue(), 'Synthetic Canary');
    assert.equal(await signup.locator('input[name=email]').inputValue(), 'browser+exact@example.test');
    assert.equal(await signup.locator('input[name=password]').inputValue(), 'synthetic-password');
    await submitSignup.click();
    await signup.waitForURL('**/signup?message=requested');
    assert.equal(signupAttempts.length, 2);
    assert.notEqual(signupAttempts[0], signupAttempts[1], 'Signup retry must use a fresh token');
    assert.equal(mail.get('email').email, 'browser+exact@example.test');
    const firstEmailToken = mail.get('email').token;
    await signup.goto(web + '/verify-email');
    await signup.locator('input[name=email]').fill('browser+exact@example.test');
    await signup.getByRole('button', { name: 'Resend link' }).click();
    await signup.waitForURL('**/verify-email?message=requested');
    assert.notEqual(mail.get('email').token, firstEmailToken);
    await signup.goto(web + '/auth/confirm?type=email&token_hash=' + mail.get('email').token);
    await signup.getByRole('button', { name: 'Verify your email' }).click();
    await signup.waitForURL('**/dashboard');
    await signup.getByRole('button', { name: 'Sign out' }).click();
    await signup.waitForURL('**/login');
    await signup.goto(web + '/forgot-password');
    await signup.locator('input[name=email]').fill('browser+exact@example.test');
    await signup.locator('button[type=submit]').click();
    await signup.waitForURL('**/forgot-password?message=requested');
    await signup.goto(web + '/auth/confirm?type=recovery&token_hash=' + mail.get('recovery').token);
    await signup.getByRole('button', { name: 'Continue to reset your password' }).click();
    await signup.waitForURL('**/reset-password');
    await signup.locator('input[name=password]').fill('synthetic-new-password');
    await signup.locator('input[name=confirmPassword]').fill('synthetic-new-password');
    await signup.locator('button[type=submit]').click();
    await signup.waitForURL('**/login?message=password-updated');
    assert(recovered);
    await signup.close();
    evidence.push('signup blocks expiry and duplicate submission, preserves fields and retries with a fresh token');
    evidence.push('signup exact address, verification resend, confirmation, recovery and password reset with fixture email');
    if (process.env.DOCUMIND_AUTH_ONLY) {
      for (const width of [1366, 390]) {
        const page = await login(`browser-owner-${width}@example.test`, width);
        await page.close();
        evidence.push(`login and transient CAPTCHA recovery at ${width}px`);
      }
      assert.equal(challengeFailures, 2);
      assert.deepEqual(browserErrors, []);
      return;
    }
    for (const width of [1366, 390]) {
    const firstEmail = `browser-owner-${width}@example.test`;
    const owner = await login(firstEmail, width);
    await owner.getByRole('button', { name: 'Upload Document' }).waitFor();
    assert.equal(await owner.getByRole('button', { name: 'Check upload availability' }).count(), 0);
    await owner.locator('input[type=file]:enabled').waitFor({ state: 'attached' });
    evidence.push(`login and transient CAPTCHA recovery at ${width}px`);
    failNextReadiness = true;
    readinessRecovered = false;
    await owner.locator('input[type=file]').setInputFiles({
      name: 'Synthetic browser.pdf', mimeType: 'application/pdf', buffer: pdf,
    });
    await owner.getByText('Queued for a worker', { exact: true }).waitFor();
    assert.equal(readinessRecovered, true, 'Readiness recovered before initiating the upload');
    const doc = [...docs.values()].find(row => row.user_id === accounts.get(firstEmail).user.id);
    doc.created_at = '2026-12-07T00:30:00Z';
    await owner.reload();
    await owner.getByText('Queued for a worker', { exact: true }).waitFor();
    assert.equal(await owner.locator('tbody time').textContent(), 'Dec 7, 2026');
    doc.status = 'failed';
    await owner.getByText('failed', { exact: true }).waitFor();
    await owner.getByRole('button', { name: 'Retry' }).click();
    await owner.getByText('Queued for a worker', { exact: true }).waitFor();
    doc.status = 'ready';
    await owner.getByRole('link', { name: 'Ask AI' }).waitFor();
    const expectedLists = listRequests;
    await new Promise(resolve => setTimeout(resolve, 4500));
    assert.equal(listRequests, expectedLists, 'Polling stops after ready');
    evidence.push('upload-register-refresh-failure-retry-ready-terminal-polling');
    inferenceGrants.set(doc.user_id, false);
    transientReads.set(doc.user_id, new Set([
      '/api/v1/documents/' + doc.id,
      '/api/v1/documents/' + doc.id + '/download-url',
      '/api/v1/me/inference-authorization',
      '/api/v1/conversations',
    ]));
    const historyReady = owner.waitForResponse(response =>
      new URL(response.url()).pathname === '/api/v1/conversations' &&
      response.request().method() === 'GET' && response.status() === 200);
    await owner.getByRole('link', { name: 'Ask AI' }).click();
    if (width < 1024) await owner.getByRole('button', { name: 'Chats', exact: true }).click();
    await historyReady;
    if (width < 1024) await owner.getByRole('button', { name: 'Chats', exact: true }).click();
    const consent = owner.getByRole('region', { name: 'AI chat permission' });
    const enable = owner.getByRole('button', { name: 'Enable AI chat' });
    const composer = owner.locator('textarea');
    await enable.waitFor();
    await composer.waitFor({ state: 'visible' });
    const before = await composer.boundingBox();
    assert(before && before.y >= 0 && before.y + before.height <= 844, 'Composer stays in viewport while consent is open');
    await enable.click();
    await owner.getByText('AI chat enabled.', { exact: true }).waitFor();
    await consent.waitFor({ state: 'hidden' });
    assert.equal(await enable.count(), 0, 'Enable action is removed after authorization');
    const after = await composer.boundingBox();
    assert(after && Math.abs(after.y - before.y) <= 1 && Math.abs(after.x - before.x) <= 1, 'Consent must not move the composer');
    assert(after.y + after.height <= 844, 'Composer stays in viewport after consent');
    assert.equal(inferenceGrants.get(doc.user_id), true);
    if (width < 1024) await owner.getByRole('button', { name: 'Preview', exact: true }).click();
    await owner.locator('object[type="application/pdf"]').waitFor();
    if (width < 1024) await owner.getByRole('button', { name: 'Back to chat' }).click();
    assert.equal(transientReads.get(doc.user_id).size, 0, 'All first-load transient failures recovered without navigation');
    evidence.push('first-visit metadata, preview, history and permission retry at ' + width + 'px');
    await owner.getByRole('combobox', { name: 'Answer depth' }).selectOption('high');
    assert(await owner.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

    await owner.getByPlaceholder('Ask a question about this document...').fill('Synthetic question');
    await owner.getByTitle('Send question').click();
    await owner.getByText('Synthetic streamed answer. [Source: 1]', { exact: true }).waitFor();
    await owner.getByText('p.1', { exact: true }).waitFor();
    assert.equal(lastDepth, 'high');
    await owner.getByRole('button', { name: 'Copy answer' }).click();
    assert.equal(await owner.evaluate(() => navigator.clipboard.readText()), 'Synthetic streamed answer. [Source: 1]');
    await owner.getByRole('button', {name: 'Go to page 1 in Synthetic study'}).click();
    assert((await owner.locator('object').getAttribute('data')).endsWith('#page=1'));
    if (width < 1024) await owner.getByRole('button', { name: 'Back to chat' }).click();
    const ownedChat = [...conversations.values()].find(row => row.user_id === doc.user_id).id;
    await owner.waitForURL(url => url.searchParams.get('conversation') === ownedChat);
    await owner.reload();
    await owner.getByText('Synthetic streamed answer. [Source: 1]', { exact: true }).waitFor();
    await owner.getByText('Checking AI chat permission…', { exact: true }).waitFor({ state: 'hidden' });
    assert.equal(await owner.getByRole('button', { name: 'Enable AI chat' }).count(), 0);
    evidence.push('pdf-preview-create-chat-stream-citation-refresh');
    await owner.getByPlaceholder('Ask a question about this document...').fill('Synthetic cancellation');
    await owner.getByTitle('Send question').click();
    await owner.getByRole('button', { name: 'Cancel', exact: true }).click();
    await owner.getByText('Response cancelled.', { exact: true }).waitFor();
    if (width < 1024) await owner.getByRole('button', {name:'Chats', exact:true}).click();
    await owner.getByTitle('New Chat', { exact: true }).click();
    await owner.waitForURL(url => !url.searchParams.has('conversation'));
    await owner.getByPlaceholder('Ask a question about this document...').fill('Synthetic second question');
    await owner.getByTitle('Send question').click();
    await owner.getByText('Second fixture answer.', { exact: true }).waitFor();
    const secondChat = new URL(owner.url()).searchParams.get('conversation');
    const sameDocumentRequests = [];
    const onRequest = request => {
      if (request.headers().rsc === '1' && request.url().startsWith(web)) sameDocumentRequests.push(request);
    };
    owner.on('request', onRequest);
    if (width < 1024) await owner.getByRole('button', {name:'Chats', exact:true}).click();
    await owner.getByRole('button', { name: /Synthetic question/ }).click();
    await owner.getByText('Synthetic streamed answer. [Source: 1]', { exact: true }).waitFor();
    assert.equal(await owner.getByText('Second fixture answer.', { exact: true }).count(), 0);
    await owner.goBack();
    await owner.waitForURL(url => url.searchParams.get('conversation') === secondChat);
    await owner.getByText('Second fixture answer.', { exact: true }).waitFor();
    await owner.goForward();
    await owner.getByText('Synthetic streamed answer. [Source: 1]', { exact: true }).waitFor();
    owner.off('request', onRequest);
    assert.equal(sameDocumentRequests.length, 0, 'Switching and traversing conversation history stays client-side');
    evidence.push('conversation-switch-keeps-histories-separate');
    await owner.getByRole('button', { name: 'Privacy settings' }).click();
    await owner.getByRole('button', { name: 'Disable AI chat' }).click();
    await owner.getByText('AI chat permission revoked.', { exact: true }).waitFor();
    await owner.getByRole('button', { name: 'Close', exact: true }).click();
    await owner.getByText('Synthetic streamed answer. [Source: 1]', { exact: true }).waitFor();
    await owner.getByPlaceholder('Ask a question about this document...').fill('Synthetic revoked request');
    await owner.getByTitle('Send question').click();
    await owner.getByText('Chat is unavailable. Check Privacy settings.', { exact: true }).waitFor();
    await owner.getByRole('button', { name: 'Privacy settings' }).click();
    await owner.getByRole('button', { name: 'Enable AI chat' }).click();
    await owner.getByText('AI chat enabled.', { exact: true }).waitFor();
    await consent.waitFor({ state: 'hidden' });
    await owner.getByPlaceholder('Ask a question about this document...').fill('Synthetic quota denial');
    await owner.getByTitle('Send question').click();
    await owner.getByRole('alert').filter({ hasText: 'The application’s chat request or active stream limit was reached.' }).waitFor();
    const draft = owner.getByPlaceholder('Ask a question about this document...');
    assert.equal(await draft.inputValue(), 'Synthetic quota denial');
    const send = owner.getByTitle('Send question');
    await owner.waitForFunction(() => !document.querySelector('button[title="Send question"]')?.disabled);
    const persistedBeforeRetry = conversations.get(ownedChat).messages.length;
    await draft.fill('Synthetic throttled request');
    await send.click();
    await owner.getByRole('alert').filter({ hasText: 'Groq is rate limiting chat.' }).waitFor();
    assert.equal(await draft.inputValue(), 'Synthetic throttled request');
    assert.equal(await owner.getByText('Synthetic throttled request', { exact: true }).and(owner.locator('div')).count(),
      0, 'A throttled question should live only in the draft, with no message bubble');
    assert.equal(await send.isDisabled(), true);
    await owner.waitForFunction(() => !document.querySelector('button[title="Send question"]')?.disabled);
    assert.equal(conversations.get(ownedChat).messages.length, persistedBeforeRetry);
    await send.click();
    await owner.getByText('Retry succeeded. [Source: 1]', { exact: true }).waitFor();
    assert.equal(conversations.get(ownedChat).messages.length, persistedBeforeRetry + 2);
    evidence.push('inference-revocation-refresh-and-quota-feedback');
    const otherEmail = `browser-other-${width}@example.test`;
    const other = await login(otherEmail, width);
    await other.goto(web + '/dashboard/documents/' + doc.id + '?conversation=' + ownedChat);
    if (width < 1024) await other.getByRole('button', { name: 'Preview', exact: true }).click();
    await other.getByText('Document unavailable', {exact:true}).waitFor();
    assert.equal(await other.locator('object[type="application/pdf"]').count(), 0);
    assert.equal(await other.getByText(doc.original_filename, { exact: true }).count(), 0);
    assert.equal(await other.getByText('Synthetic streamed answer. [Source: 1]', { exact: true }).count(), 0);
    evidence.push('foreign-document-and-conversation-not-rendered');
    const wordId = randomUUID();
    docs.set(wordId, { ...doc, id: wordId, original_filename: 'Synthetic browser.docx',
      file_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
    await owner.goto(web + '/dashboard/documents/' + wordId);
    if (width < 1024) await owner.getByRole('button', { name: 'Preview', exact: true }).click();
    await owner.getByRole('link', { name: 'Download original document' }).waitFor();
    assert.equal(await owner.locator('object').count(), 0, 'DOCX must not be embedded as a PDF');
    evidence.push('DOCX workspace opens without an automatic download at ' + width + 'px');
    docs.delete(wordId);
    await owner.goto(web + '/dashboard');
    owner.once('dialog', dialog => dialog.accept());
    failNextReadiness = true;
    readinessRecovered = false;
    await owner.getByTitle('Delete document').click();
    await owner.getByText(doc.original_filename, { exact: true }).waitFor({ state: 'detached' });
    assert.equal(readinessRecovered, true, 'Readiness recovered before deleting the fixture');
    await owner.getByRole('button', { name: 'Sign out' }).click();
    await owner.waitForURL('**/login');
    await owner.goto(web + '/dashboard');
    await owner.waitForURL('**/login');
    tokens.delete(accounts.get(otherEmail).access_token);
    await other.goto(web + '/dashboard');
    await other.waitForURL('**/login');
    evidence.push(`delete, logout, stale session and two fixture accounts at ${width}px`);
    await owner.close();
    await other.close();
    }
    assert.equal(challengeFailures, 4);
    assert.deepEqual(browserErrors, []);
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
