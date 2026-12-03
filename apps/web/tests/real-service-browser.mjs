import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright'

const site = 'http://127.0.0.1:3000'
const api = 'http://127.0.0.1:18001/api/v1'
const supabase = 'http://127.0.0.1:54321'
const filename = 'browser-audit.pdf'
const completed = []
let stage = 'fixture setup'
let browser

function check(condition) {
  if (!condition) throw new Error('Assertion failed')
}

async function account(serviceKey) {
  const email = `browser-${randomUUID()}@example.com`
  const password = randomUUID()
  const response = await fetch(`${supabase}/auth/v1/admin/users`, {
    method: 'POST',
    headers: {
      apikey: serviceKey,
      Authorization: `Bearer ${serviceKey}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ email, password, email_confirm: true }),
  })
  check(response.ok)
  return { email, password }
}

async function login(user) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  await page.goto(`${site}/dashboard`)
  await page.waitForURL('**/login')
  await page.locator('#email').fill(user.email)
  await page.locator('#password').fill(user.password)
  await page.getByRole('button', { name: 'Sign In', exact: true }).click()
  await page.waitForURL('**/dashboard')
  await page.getByRole('heading', { name: 'Your Documents' }).waitFor()
  return page
}

function observeResponse(page, predicate) {
  const response = page.waitForResponse(predicate)
  // A failed earlier browser action can leave multiple observers pending.
  response.catch(() => {})
  return response
}

function responseFor(page, path, method = 'GET') {
  return observeResponse(page, response =>
    response.url() === `${api}${path}` && response.request().method() === method,
  )
}

async function expectPhysicalPage(page, viewer, number) {
  // Use the composited Chromium screenshot. The native plugin is outside the app DOM.
  // The synthetic PDF paints page 1 red and page 2 blue.
  const deadline = Date.now() + 15_000
  while (Date.now() < deadline) {
    const shot = await viewer.screenshot({ timeout: 3000 })
    const matching = await page.evaluate(async ({ png, expected }) => {
      const bitmap = await createImageBitmap(await (await fetch(`data:image/png;base64,${png}`)).blob())
      const context = new OffscreenCanvas(bitmap.width, bitmap.height).getContext('2d')
      context.drawImage(bitmap, 0, 0)
      const { data } = context.getImageData(
        Math.floor(bitmap.width * 0.4), Math.floor(bitmap.height * 0.25),
        Math.floor(bitmap.width * 0.4), Math.floor(bitmap.height * 0.55),
      )
      bitmap.close()
      let red = 0
      let blue = 0
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] > 200 && data[i + 1] < 40 && data[i + 2] < 40) red++
        if (data[i + 2] > 200 && data[i + 1] < 40 && data[i] < 40) blue++
      }
      const expectedPixels = expected === 1 ? red : blue
      return expectedPixels > data.length / 16 && expectedPixels > (expected === 1 ? blue : red) * 2
    }, { png: shot.toString('base64'), expected: number })
    if (matching) return
    await new Promise(resolve => setTimeout(resolve, 200))
  }
  throw new Error('Expected physical PDF page was not drawn')
}

try {
  check(process.env.GITHUB_ACTIONS === 'true')
  const status = JSON.parse(await readFile(process.env.DOCUMIND_STATUS_FILE, 'utf8'))
  const owner = await account(status.SERVICE_ROLE_KEY)
  const stranger = await account(status.SERVICE_ROLE_KEY)
  browser = await chromium.launch({ channel: 'chromium' })
  stage = 'signed-out redirect and owner login'
  const page = await login(owner)
  page.setDefaultTimeout(20_000)
  completed.push(stage)

  stage = 'signed upload and document registration'
  const signed = responseFor(page, '/documents/signed-url', 'POST')
  const registered = responseFor(page, '/documents/register', 'POST')
  const uploaded = observeResponse(page, response =>
    new URL(response.url()).pathname.startsWith('/storage/v1/object/upload/sign/') &&
    response.request().method() === 'PUT',
  )
  await page.locator('input[type=file]:enabled').waitFor({ state: 'attached' })
  await page.locator('input[type=file]').setInputFiles({
    name: filename, mimeType: 'application/pdf',
    buffer: await readFile(join(process.env.DOCUMIND_BROWSER_DIR, 'document.pdf')),
  })
  const results = await Promise.all([signed, uploaded, registered])
  check(results.every(result => result.ok()))
  completed.push(stage)

  stage = 'document processing progress and readiness'
  const row = page.getByRole('row').filter({ hasText: filename })
  await row.getByRole('button', { name: 'Cancel processing' }).waitFor()
  const open = row.getByRole('link', { name: 'Ask AI' })
  await open.waitFor({ timeout: 75_000 })
  const documentPath = await open.getAttribute('href')
  check(documentPath?.startsWith('/dashboard/documents/'))
  const documentId = documentPath.split('/').at(-1)
  completed.push(stage)

  stage = 'open owned document and signed preview'
  const preview = responseFor(page, `/documents/${documentId}/download-url`)
  await open.click()
  check((await preview).ok())
  const viewer = page.locator('object[type="application/pdf"]')
  await viewer.waitFor()
  await expectPhysicalPage(page, viewer, 1)
  completed.push(stage)

  stage = 'create conversation and authorized SSE'
  const created = responseFor(page, '/conversations', 'POST')
  const streamResult = observeResponse(page, response =>
    response.url().startsWith(`${api}/conversations/`) &&
    response.url().endsWith('/messages') && response.request().method() === 'POST',
  )
  const question = 'What evidence is on page 2?'
  const composer = page.getByPlaceholder('Ask a question about this document...')
  await composer.fill(question)
  await composer.press('Enter')
  const conversation = await created
  check(conversation.ok())
  const conversationId = (await conversation.json()).id
  const stream = await streamResult
  const body = await stream.text()
  check(stream.ok() && body.includes('Synthetic page evidence') &&
        body.trimEnd().endsWith('data: [DONE]') && !body.includes('"error":'))
  completed.push(stage)

  stage = 'citation display and physical page'
  const citation = page.getByText('p.2', { exact: true })
  await citation.waitFor()
  completed.push(stage)
  await citation.click()
  const moved = await page.waitForFunction(
    () => {
      const pdf = document.querySelector('object[type="application/pdf"]')
      return pdf !== null && new URL(pdf.data).hash === '#page=2'
    },
    undefined,
    { timeout: 2500 },
  ).then(() => true, () => false)

  stage = 'citation navigation to physical page'
  check(moved)
  await expectPhysicalPage(page, viewer, 2)
  completed.push(stage)

  stage = 'conversation and citation persist after refresh'
  await page.waitForURL(url => url.searchParams.get('conversation') === conversationId)
  const persisted = responseFor(page, `/conversations/${conversationId}`)
  const signedPreview = `${api}/documents/${documentId}/download-url`
  let releasePreview
  const previewGate = new Promise(resolve => { releasePreview = resolve })
  const delayPreview = async route => {
    await previewGate
    await route.continue()
  }
  await page.route(signedPreview, delayPreview)
  try {
    await page.reload({ waitUntil: 'domcontentloaded' })
    check((await persisted).ok())
    await page.getByText(/Synthetic page evidence/).waitFor()
    await citation.waitFor()
    await page.getByText('Loading document...', { exact: true }).waitFor()
    const jump = page.getByRole('button', { name: /^Go to page 2 in / })
    await jump.press('Enter')
    releasePreview()
    await expectPhysicalPage(page, viewer, 2)
    await jump.press('Space')
    await expectPhysicalPage(page, viewer, 2)
  } finally {
    releasePreview()
    await page.unroute(signedPreview, delayPreview)
  }
  completed.push(stage)
  completed.push('keyboard and repeated citation while preview is loading')

  stage = 'rapid citation selection keeps the latest page'
  const nextAnswer = responseFor(page, `/conversations/${conversationId}/messages`, 'POST')
  await composer.fill('What evidence is on page 1?')
  await composer.press('Enter')
  check((await (await nextAnswer).text()).trimEnd().endsWith('data: [DONE]'))
  const firstPage = page.getByRole('button', { name: /^Go to page 1 in / })
  await firstPage.click()
  await expectPhysicalPage(page, viewer, 1)
  await page.evaluate(() => {
    const buttons = Array.from(document.querySelectorAll('button'))
    const first = buttons.find(button => button.getAttribute('aria-label')?.startsWith('Go to page 1 in '))
    const second = buttons.find(button => button.getAttribute('aria-label')?.startsWith('Go to page 2 in '))
    if (!first || !second) throw new Error('Missing page controls')
    second.click()
    first.click()
    second.click()
  })
  await expectPhysicalPage(page, viewer, 2)
  completed.push(stage)

  stage = 'cross-user access rejected'
  const other = await login(stranger)
  const foreignFile = responseFor(other, `/documents/${documentId}/download-url`)
  const foreignChat = responseFor(other, `/conversations/${conversationId}`)
  await other.goto(`${site}${documentPath}?conversation=${conversationId}`, { waitUntil: 'domcontentloaded' })
  check((await foreignFile).status() === 404 && (await foreignChat).status() === 404)
  await other.getByText('Failed to load preview', { exact: true }).waitFor()
  check(await other.getByText(/Synthetic page evidence/).count() === 0)
  completed.push(stage)

  stage = 'document deletion and signed-out redirect'
  await page.goto(`${site}/dashboard`)
  const deleted = responseFor(page, `/documents/${documentId}`, 'DELETE')
  page.once('dialog', dialog => dialog.accept())
  await row.getByTitle('Delete document').click()
  check((await deleted).status() === 204)
  await row.waitFor({ state: 'hidden' })
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.waitForURL('**/login')
  await page.goto(`${site}${documentPath}`, { waitUntil: 'domcontentloaded' })
  await page.waitForURL('**/login')
  completed.push(stage)

  console.log(JSON.stringify({ passed: completed }))
} catch (error) {
  console.log(JSON.stringify({ passed: completed, failed: stage, error_type: error.name }))
  process.exitCode = 1
} finally {
  await browser?.close()
}
