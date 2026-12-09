import assert from 'node:assert/strict'
import test from 'node:test'
import { readWithRecovery } from '../lib/read-with-recovery.ts'

test('recovers after an outage longer than the old workspace budget', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const fetch = t.mock.method(globalThis, 'fetch', async () => {
    return new Response(null, { status: fetch.mock.callCount() < 5 ? 503 : 200 })
  })
  const pending = readWithRecovery('http://fixture.invalid/workspace')
  await Promise.resolve()
  for (const delay of [500, 1500, 10_000, 25_000, 40_000]) {
    t.mock.timers.tick(delay)
    await Promise.resolve()
    await Promise.resolve()
  }
  assert.equal((await pending).status, 200)
  assert.equal(fetch.mock.callCount(), 6)
})

test('a canceled workspace stops retrying in backoff', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => new Response(null, { status: 503 }))
  const controller = new AbortController()
  const pending = readWithRecovery('http://fixture.invalid/workspace', { signal: controller.signal })
  await Promise.resolve()
  controller.abort()
  await assert.rejects(pending, { name: 'AbortError' })
  assert.equal(fetch.mock.callCount(), 1)
})

test('writes and authorization refusals are never retried', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => new Response(null, { status: 403 }))
  for (const method of ['POST', 'PUT', 'DELETE']) {
    await assert.rejects(readWithRecovery('http://fixture.invalid/workspace', { method }), /Only GET/)
  }
  assert.equal(fetch.mock.callCount(), 0)
  assert.equal((await readWithRecovery('http://fixture.invalid/workspace')).status, 403)
  assert.equal(fetch.mock.callCount(), 1)
})
