'use client'

import { readWithRecovery } from '@/lib/read-with-recovery'

import { useCallback, useEffect, useId, useRef, useState } from 'react'

type Authorization = {
  version: string
  notice: string
  eligible: boolean
  authorized: boolean
  can_revoke: boolean
}

const endpoint = `${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'}/api/v1/me/inference-authorization`

export function InferenceAuthorization({ accessToken, onRevoked }: { accessToken: string; onRevoked: () => void }) {
  const [record, setRecord] = useState<Authorization>()
  const [busy, setBusy] = useState(true)
  const [status, setStatus] = useState('')
  const pending = useRef(true)
  const lifecycle = useRef<AbortController | null>(null)
  const [open, setOpen] = useState(false)
  const panelId = useId()

  const request = useCallback((signal: AbortSignal, authorized?: boolean, version?: string) => {
    const send = authorized === undefined ? readWithRecovery : fetch
    return send(endpoint, {
      method: authorized === undefined ? 'GET' : 'POST',
      headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' },
      body: authorized === undefined ? undefined : JSON.stringify({ authorized, version }),
      signal: authorized === undefined ? signal : AbortSignal.any([signal, AbortSignal.timeout(25_000)]),
      cache: 'no-store',
    }).then(async response => {
      if (signal.aborted) return
      if (!response.ok) {
        setRecord(undefined)
        setStatus(response.status === 409 ? 'The notice changed. Reload it before granting authorization.'
          : 'AI chat permission could not be checked. Try again.')
        setOpen(true)
        return
      }
      const next: Authorization = await response.json()
      if (signal.aborted) return
      setRecord(next)
      // Close immediately after a confirmed grant; reopening privacy settings is optional.
      setOpen(!next.authorized)
      if (authorized === false) onRevoked()
      if (authorized !== undefined) setStatus(authorized ? 'AI chat enabled.' : 'AI chat permission revoked.')
    }).catch(() => {
      if (!signal.aborted) {
        setRecord(undefined)
        setStatus('AI chat permission could not be checked. Try again.')
        setOpen(true)
      }
    }).finally(() => {
      if (!signal.aborted) {
        pending.current = false
        setBusy(false)
      }
    })
  }, [accessToken, onRevoked])

  useEffect(() => {
    const controller = new AbortController()
    lifecycle.current = controller
    pending.current = true
    void request(controller.signal)
    return () => controller.abort()
  }, [request])

  function submit(authorized?: boolean) {
    const signal = lifecycle.current?.signal
    if (!signal || signal.aborted || pending.current) return
    pending.current = true
    setBusy(true)
    setStatus('')
    void request(signal, authorized, record?.version)
  }

  return (
    <div className="relative z-20 flex h-10 shrink-0 items-center justify-between gap-2 border-b border-zinc-200 bg-white px-3 text-xs dark:border-zinc-800 dark:bg-zinc-950"
      onKeyDown={event => { if (event.key === 'Escape') setOpen(false) }}>
      <span role="status" className="min-w-0 truncate text-zinc-600 dark:text-zinc-300">
        {busy ? 'Checking AI chat permission…' : status || (record?.authorized
          ? 'AI chat enabled.' : record?.eligible ? 'AI chat permission required.' : 'AI chat unavailable.')}
      </span>
      <button type="button" className="shrink-0 rounded px-2 py-1 text-zinc-600 underline-offset-4 hover:underline focus-visible:outline-2 dark:text-zinc-300"
        aria-expanded={open} aria-controls={panelId} onClick={() => setOpen(value => !value)}>Privacy settings</button>
      {open && (
        <section id={panelId} aria-label="AI chat permission" className="absolute inset-x-2 top-full z-30 mt-1 max-h-[min(55dvh,28rem)] overflow-y-auto overscroll-contain rounded-lg border border-zinc-200 bg-white p-4 text-sm text-zinc-900 shadow-lg dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100">
          <div className="mb-3 flex items-center justify-between gap-3">
            <h3 className="font-semibold">{record?.authorized ? 'AI chat privacy' : 'Enable AI chat'}</h3>
            <button type="button" className="shrink-0 rounded px-2 py-1 text-xs underline" onClick={() => setOpen(false)}>Close</button>
          </div>
          {record ? (
            <div className="space-y-3">
              <p className="break-words leading-relaxed">{record.notice}</p>
              {!record.eligible && <p>AI chat is not available for this account yet.</p>}
              <div className="flex flex-wrap gap-2">
                {record.eligible && !record.authorized && <button type="button" disabled={busy}
                  className="rounded-md bg-zinc-900 px-3 py-2 font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
                  onClick={() => submit(true)}>Enable AI chat</button>}
                {record.can_revoke && <button type="button" disabled={busy}
                  className="rounded-md border border-zinc-300 px-3 py-2 disabled:opacity-50 dark:border-zinc-700"
                  onClick={() => submit(false)}>Disable AI chat</button>}
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <p>{busy ? 'Checking AI chat permission…' : status || 'AI chat permission could not be checked.'}</p>
              {!busy && <button type="button" className="underline" onClick={() => submit()}>Try again</button>}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
