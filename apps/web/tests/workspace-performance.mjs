import { randomUUID } from 'node:crypto';

export async function fixtureDelay(path) {
  const delay = path === '/auth/v1/user' ? 95
    : path.startsWith('/rest/') ? 100
    : path.endsWith('/download-url') ? 230
    : path.startsWith('/fixture-pdf/') ? 240
    : path.startsWith('/api/v1/conversations') ? 170
    : path.startsWith('/api/v1/documents/') ? 125 : 0;
  if (delay) await new Promise(resolve => setTimeout(resolve, delay));
}

function installObservers() {
  const report = window.fixturePerformance = { lcp: 0, cls: 0, inp: 0, long: [], renders: {}, reactCommits: 0, profilingFibers: 0 };
  const observer = (type, consume, durationThreshold) => {
    if (!PerformanceObserver.supportedEntryTypes.includes(type)) return;
    new PerformanceObserver(list => list.getEntries().forEach(consume)).observe({ type, buffered: true, durationThreshold });
  };
  observer('largest-contentful-paint', entry => { report.lcp = entry.startTime; });
  observer('layout-shift', entry => { if (!entry.hadRecentInput) report.cls += entry.value; });
  observer('event', entry => { if (entry.interactionId) report.inp = Math.max(report.inp, entry.duration); }, 16);
  observer('longtask', entry => report.long.push(entry.duration));
  let lastCommit = 0;
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true,
    inject: () => 1,
    onCommitFiberRoot(_id, root) {
      report.reactCommits++;
      const measure = fiber => {
        for (let node = fiber; node; node = node.sibling) {
          const props = node.memoizedProps;
          const name = props?.initialPage !== undefined && props?.ownerId ? 'DocumentDashboard'
            : props?.activeConversationId !== undefined && props?.onSelectConversation ? 'ChatHistorySidebar'
            : props?.activeConversationId !== undefined && props?.onCitationSelected ? 'ChatPanel'
            : props?.documentId && props?.accessToken && Object.hasOwn(props, 'navigation') ? 'DocumentViewer'
            : props?.documentId && props?.accessToken ? 'DocumentWorkspace'
            : props?.remarkPlugins && props?.disallowedElements?.includes('img') ? 'Markdown'
            : node.type?.displayName ?? node.type?.name ?? node.type?.type?.name;
          const rendered = node.actualDuration > 0 && node.actualStartTime >= lastCommit;
          if (rendered) report.profilingFibers++;
          if (name && /^(DocumentDashboard|DocumentWorkspace|DocumentViewer|ChatHistorySidebar|ChatPanel|ReactMarkdown|Markdown|MessageBubble)$/.test(name)
              && rendered && (node.flags & 1)) {
            const row = report.renders[name] ??= { commits: 0, renderMs: 0 };
            row.commits++;
            row.renderMs += node.actualDuration;
          }
          if (node.child) measure(node.child);
        }
      };
      measure(root.current);
      lastCommit = performance.now();
    },
  };
  document.addEventListener('click', () => { report.clicked = performance.now(); }, true);
}

async function measureClick(page, control, visible, feedback, complete, ready) {
  await page.evaluate(targets => {
    const report = window.fixturePerformance;
    const marks = report.interaction = {};
    report.clicked = undefined;
    const visible = element => element?.getClientRects().length && getComputedStyle(element).visibility !== 'hidden';
    const frame = () => {
      if (report.interaction !== marks) return;
      if (report.clicked !== undefined) {
        for (const [key, [selector, text]] of Object.entries(targets)) {
          if (marks[key] === undefined && [...document.querySelectorAll(selector)].some(el => visible(el) && (!text || el.textContent.includes(text)))) {
            marks[key] = performance.now() - report.clicked;
          }
        }
        if (marks.complete !== undefined && (!targets.ready || marks.ready !== undefined)) {
          marks.feedback ??= marks.complete;
          return;
        }
      }
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }, ready ? { feedback, complete, ready } : { feedback, complete });
  await control.click();
  await visible.waitFor();
  await page.waitForFunction(needsReady => {
    const marks = window.fixturePerformance.interaction;
    return marks.complete !== undefined && (!needsReady || marks.ready !== undefined);
  }, Boolean(ready));
  return page.evaluate(() => window.fixturePerformance.interaction);
}

const requestKind = path => {
  if (path === '/auth/v1/user') return 'auth';
  if (path.endsWith('/download-url')) return 'signing';
  if (path.startsWith('/fixture-pdf/')) return 'pdf';
  if (path === '/api/v1/conversations') return 'sidebar';
  if (path.startsWith('/api/v1/conversations/') && !path.endsWith('/messages')) return 'thread';
  if (path.startsWith('/api/v1/documents/')) return 'metadata';
  return undefined;
};

function summarize(values) {
  const sorted = values.toSorted((a, b) => a - b);
  const round = x => x === undefined ? null : Math.round(x * 10) / 10;
  return { n: sorted.length, p50: round(sorted[Math.ceil(sorted.length * 0.5) - 1]),
    p95: round(sorted[Math.ceil(sorted.length * 0.95) - 1]) };
}

export async function profileWorkspace({ login, accounts, docs, conversations, web, fixtureOrigin, fixtureRequests }) {
  const runCount = Number(process.env.DOCUMIND_PROFILE_SAMPLES ?? 8);
  for (const width of [1366, 390]) {
    const email = `measure-${width}@example.test`;
    const page = await login(email, width);
    await page.addInitScript(installObservers);
    const userId = accounts.get(email).user.id;
    const docId = randomUUID();
    docs.set(docId, { id: docId, user_id: userId, original_filename: 'Performance fixture.pdf',
      status: 'ready', file_type: 'application/pdf', page_count: 10, file_size_bytes: 1024, created_at: new Date().toISOString() });
    for (const title of ['Alpha', 'Bravo']) {
      const id = randomUUID();
      conversations.set(id, { id, user_id: userId, title, document_id: docId, document_filename: 'Performance fixture.pdf',
        updated_at: new Date().toISOString(), messages: [{ role: 'assistant', content: `${title} persisted answer.` }] });
    }
    const network = [];
    page.on('requestfinished', request => {
      const { pathname, origin } = new URL(request.url());
      const kind = origin === fixtureOrigin ? requestKind(pathname)
        : origin === web && request.headers().rsc === '1' ? 'rsc' : undefined;
      if (kind) network.push({ kind, ms: request.timing().responseEnd });
    });
    const samples = {};
    const record = (name, latency) => (samples[name] ??= []).push(latency);
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Performance.enable');
    const scriptTime = async () => (await cdp.send('Performance.getMetrics')).metrics.find(metric => metric.name === 'ScriptDuration')?.value ?? 0;
    const counts = {};
    let streamedRenders;
    for (let sample = 0; sample < runCount; sample++) {
      const authStart = fixtureRequests.length;
      const started = performance.now();
      await page.reload({ waitUntil: 'commit' });
      const ask = page.getByRole('link', { name: 'Ask AI' });
      await ask.waitFor();
      record('dashboardVisible', performance.now() - started);
      await page.mouse.move(0, 0);
      await page.waitForTimeout(110);
      const navigation = await page.evaluate(() => {
        const { lcp, cls } = window.fixturePerformance;
        return { lcp, cls, ttfb: performance.getEntriesByType('navigation')[0].responseStart };
      });
      for (const [name, value] of Object.entries(navigation)) record(name, value);
      const scriptStart = await scriptTime();
      const before = network.length;
      const opened = await measureClick(page, ask, page.getByRole('combobox', { name: 'Answer depth' }),
        ['[role=status]', 'Opening'], ['select[aria-label="Answer depth"]'], ['textarea:not([disabled])']);
      record('openFeedback', opened.feedback);
      record('openShell', opened.complete);
      record('openReady', opened.ready);
      const switchTo = async title => {
        if (width < 1024) await page.getByRole('button', { name: 'Chats', exact: true }).click();
        const answer = `${title} persisted answer.`;
        return measureClick(page, page.getByRole('button', { name: new RegExp(title) }), page.getByText(answer),
          width < 1024 ? ['button[aria-controls=workspace-history][aria-expanded=false]']
            : ['button[aria-current=true], button[class*="bg-zinc-200/60"]', title], ['.prose p', answer]);
      };
      const switched = await switchTo('Alpha');
      record('switchFeedback', switched.feedback);
      record('switchComplete', switched.complete);
      await switchTo('Bravo');
      record('warmSwitchComplete', (await switchTo('Alpha')).complete);
      if (sample === 0) {
        const beforeStream = await page.evaluate(() => window.fixturePerformance.renders);
        await page.locator('textarea').fill('Profile a streamed response');
        await page.getByTitle('Send question').click();
        await page.getByText('Synthetic streamed answer. [Source: 1]', { exact: true }).waitFor();
        const afterStream = await page.evaluate(() => window.fixturePerformance.renders);
        streamedRenders = Object.fromEntries(Object.entries(afterStream).map(([name, value]) => [name, {
          commits: value.commits - (beforeStream[name]?.commits ?? 0),
          renderMs: Math.round(100 * (value.renderMs - (beforeStream[name]?.renderMs ?? 0))) / 100,
        }]));
      }
      if (width >= 1024) await page.locator('object[type="application/pdf"]').waitFor();
      const back = await measureClick(page, page.getByRole('link', { name: 'Back to dashboard' }), ask,
        ['[role=status]', 'Loading'], ['a[href^="/dashboard/documents/"]', 'Ask AI']);
      record('backFeedback', back.feedback);
      record('backComplete', back.complete);
      record('scriptMs', (await scriptTime() - scriptStart) * 1000);
      const metrics = await page.evaluate(() => window.fixturePerformance);
      record('reactCommits', metrics.reactCommits);
      record('profilingFibers', metrics.profilingFibers);
      record('inp', metrics.inp);
      record('longTasks', metrics.long.length);
      record('maxLongTask', Math.max(0, ...metrics.long));
      for (const { kind, ms } of [...network.slice(before), ...fixtureRequests.slice(authStart)]) {
        counts[kind] = (counts[kind] ?? 0) + 1;
        record(`${kind}Ms`, ms);
      }
    }
    console.log(JSON.stringify({ width, interactionSamples: runCount, counts, streamedRenders,
      metrics: Object.fromEntries(Object.entries(samples).map(([key, values]) => [key, summarize(values)])) }));
    await page.close();
  }
}
