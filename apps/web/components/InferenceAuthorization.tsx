'use client'

import { useCallback, useEffect, useRef, useState } from 'react'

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

  const request = useCallback((signal: AbortSignal, authorized?: boolean, version?: string) => {
    return fetch(endpoint, {
      method: authorized === undefined ? 'GET' : 'POST',
      headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' },
      body: authorized === undefined ? undefined : JSON.stringify({ authorized, version }),
      signal: AbortSignal.any([signal, AbortSignal.timeout(25_000)]),
      cache: 'no-store',
    }).then(async response => {
      if (signal.aborted) return
      if (!response.ok) {
        setRecord(undefined)
        setStatus(response.status === 409 ? 'The notice changed. Reload it before granting authorization.'
          : 'AI chat permission could not be checked. Try again.')
        return
      }
      const next: Authorization = await response.json()
      if (signal.aborted) return
      setRecord(next)
      if (next.eligible && !next.authorized) setOpen(true)
      if (authorized === false) onRevoked()
      if (authorized !== undefined) setStatus(authorized ? 'AI chat enabled.' : 'AI chat permission revoked.')
    }).catch(() => {
      if (!signal.aborted) {
        setRecord(undefined)
        setStatus('AI chat permission could not be checked. Try again.')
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
    <div className="border-b px-3 py-2 text-sm">
      <button type="button" className="underline" aria-expanded={open}
        onClick={() => setOpen(value => !value)}>AI chat permission</button>
      {open && record && (
        <div className="mt-2 space-y-2">
          <p>{record.notice}</p>
          <p>{record.authorized ? 'AI chat is enabled.' : 'Allow AI chat once to ask questions.'}</p>
          {!record.eligible && <p>AI chat is not available for this account yet.</p>}
          <div className="flex flex-wrap gap-2">
            {record.eligible && !record.authorized && <button type="button" disabled={busy} className="rounded border px-2 py-1"
              onClick={() => submit(true)}>Enable AI chat</button>}
            {record.can_revoke && <button type="button" disabled={busy} className="rounded border px-2 py-1"
              onClick={() => submit(false)}>Disable AI chat</button>}
          </div>
        </div>
      )}
      {busy && <p role="status">Checking AI chat permission…</p>}
      {status && <p role="status">{status}</p>}
      {!busy && !record && status && <button type="button" className="underline" onClick={() => submit()}>Try again</button>}
    </div>
  )
}
