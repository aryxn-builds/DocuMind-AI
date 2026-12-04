import assert from 'node:assert/strict'
import test from 'node:test'
import { citationPage } from '../lib/citation-navigation.ts'

const owned = { document_id: 'one', chunk_id: 'chunk', relevance_score: 1, page_number: 2 }

test('preserves the physical one-based page and rejects out-of-range targets', () => {
  assert.equal(citationPage(owned, 'one', 2), 2)
  assert.equal(citationPage({ ...owned, page_number: 1 }, 'one', 2), 1)
  assert.equal(citationPage(owned, 'one', 1), null)
  assert.equal(citationPage(owned, 'one', null), null)
})

test('rejects summary, missing, and malformed physical page numbers', () => {
  for (const page_number of [undefined, null, 0, -1, 1.2, '2', Infinity, Number.MAX_SAFE_INTEGER + 1]) {
    assert.equal(citationPage({ ...owned, page_number }, 'one', 4), null)
  }
})

test('a changed active document invalidates a previous or foreign citation', () => {
  assert.equal(citationPage(owned, 'two', 2), null)
  assert.equal(citationPage({ ...owned, document_id: 'two' }, 'two', 2), 2)
})
