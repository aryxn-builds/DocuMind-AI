'use client'

import { useRef, useState } from 'react'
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

  async function request(authorized?: boolean) {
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
        body: authorized === undefined ? undefined : JSON.stringify({ authorized, version: record?.version }),
        signal: AbortSignal.timeout(25_000),
        cache: 'no-store',
      })
      if (!response.ok) {
        setRecord(undefined)
        setStatus(response.status === 409 ? 'The notice changed. Reload it before granting authorization.'
          : 'External inference settings could not be confirmed. Reload to check the saved status.')
        return
      }
      setRecord(await response.json())
      if (authorized === false) onRevoked?.()
      if (authorized !== undefined) setStatus(authorized ? 'Groq inference authorized.' : 'Groq inference revoked.')
    } catch {
      setRecord(undefined)
      setStatus('External inference settings could not be confirmed. Reload to check the saved status.')
    } finally {
      pending.current = false
      setBusy(false)
    }
  }

  return (
    <details className="border-b px-3 py-2 text-sm" onToggle={event => {
      if (event.currentTarget.open && !busy) void request()
    }}>
      <summary className="cursor-pointer">External inference settings</summary>
      {record && (
        <div className="mt-2 space-y-2">
          <p>{record.notice}</p>
          <p>{record.authorized ? 'Current authorization is active.' : 'Current authorization is required for chat.'}</p>
          {!record.eligible && <p>This account is outside the document chat beta.</p>}
          <div className="flex flex-wrap gap-2">
            {record.eligible && !record.authorized && <button type="button" disabled={busy} className="rounded border px-2 py-1"
              onClick={() => void request(true)}>Allow Groq inference</button>}
            {record.can_revoke && <button type="button" disabled={busy} className="rounded border px-2 py-1"
              onClick={() => void request(false)}>Revoke Groq inference</button>}
          </div>
        </div>
      )}
      {busy && <p role="status">Checking inference authorization…</p>}
      {status && <p role="status">{status}</p>}
      {!busy && !record && status && <button type="button" className="underline" onClick={() => void request()}>Reload settings</button>}
    </details>
  )
}
