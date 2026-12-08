'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { createClient } from '@/utils/supabase/client'

type Authorization = {
  version: string
  notice: string
  eligible: boolean
  authorized: boolean
  can_revoke: boolean
}

const endpoint = `${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'}/api/v1/me/inference-authorization`

export function InferenceAuthorization({ accessToken, onRevoked }: { accessToken?: string; onRevoked?: () => void }) {
  const [record, setRecord] = useState<Authorization>()
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const pending = useRef(false)
  const [open, setOpen] = useState(false)

  const request = useCallback(async (authorized?: boolean, version?: string) => {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    setStatus('')
    try {
      const token = accessToken ?? (await createClient().auth.getSession()).data.session?.access_token
      if (!token) throw new Error('Session unavailable')
      const response = await fetch(endpoint, {
        method: authorized === undefined ? 'GET' : 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: authorized === undefined ? undefined : JSON.stringify({ authorized, version }),
        signal: AbortSignal.timeout(25_000),
        cache: 'no-store',
      })
      if (!response.ok) {
        setRecord(undefined)
        setStatus(response.status === 409 ? 'The notice changed. Reload it before granting authorization.'
          : 'AI chat permission could not be checked. Try again.')
        return
      }
      const next: Authorization = await response.json()
      setRecord(next)
      if (next.eligible && !next.authorized) setOpen(true)
      if (authorized === false) onRevoked?.()
      if (authorized !== undefined) setStatus(authorized ? 'AI chat enabled.' : 'AI chat permission revoked.')
    } catch {
      setRecord(undefined)
      setStatus('AI chat permission could not be checked. Try again.')
    } finally {
      pending.current = false
      setBusy(false)
    }
  }, [accessToken, onRevoked])

  useEffect(() => {
    if (accessToken) void request()
  }, [accessToken, request])

  return (
    <div className="border-b px-3 py-2 text-sm">
      <button type="button" className="underline" aria-expanded={open} onClick={() => {
        setOpen(value => !value)
        if (!open && !record && !busy) void request()
      }}>AI chat permission</button>
      {open && record && (
        <div className="mt-2 space-y-2">
          <p>{record.notice}</p>
          <p>{record.authorized ? 'AI chat is enabled.' : 'Allow AI chat once to ask questions.'}</p>
          {!record.eligible && <p>AI chat is not available for this account yet.</p>}
          <div className="flex flex-wrap gap-2">
            {record.eligible && !record.authorized && <button type="button" disabled={busy} className="rounded border px-2 py-1"
              onClick={() => void request(true, record.version)}>Enable AI chat</button>}
            {record.can_revoke && <button type="button" disabled={busy} className="rounded border px-2 py-1"
              onClick={() => void request(false, record.version)}>Disable AI chat</button>}
          </div>
        </div>
      )}
      {busy && <p role="status">Checking AI chat permission…</p>}
      {status && <p role="status">{status}</p>}
      {!busy && !record && status && <button type="button" className="underline" onClick={() => void request()}>Try again</button>}
    </div>
  )
}
