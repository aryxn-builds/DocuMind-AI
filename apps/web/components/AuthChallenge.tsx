'use client'

import { useEffect, useRef, useState } from 'react'

type Turnstile = {
  render: (container: HTMLElement, options: {
    sitekey: string
    theme: 'auto'
    retry: 'never'
    'refresh-expired': 'manual'
    'refresh-timeout': 'manual'
    callback: () => void
    'error-callback': (code: string) => boolean
    'expired-callback': () => void
    'timeout-callback': () => void
    'unsupported-callback': () => void
  }) => string
  remove: (widget: string) => void
}

type ChallengeFailure = { message: string; retryable: boolean }

const maxRetries = 2
let scriptRequest: Promise<Turnstile> | undefined

function loadTurnstile(): Promise<Turnstile> {
  const provider = window as Window & { turnstile?: Turnstile }
  if (provider.turnstile) return Promise.resolve(provider.turnstile)
  if (scriptRequest) return scriptRequest

  const load = new Promise<Turnstile>((resolve, reject) => {
    const script = document.createElement('script')
    script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
    script.async = true

    const fail = () => {
      window.clearTimeout(timer)
      script.remove()
      reject(new Error('Turnstile did not load'))
    }
    const timer = window.setTimeout(fail, 10_000)
    script.onload = () => {
      window.clearTimeout(timer)
      if (provider.turnstile) resolve(provider.turnstile)
      else fail()
    }
    script.onerror = fail
    document.head.append(script)
  })
  scriptRequest = load.catch((error: unknown) => {
    scriptRequest = undefined
    throw error
  })
  return scriptRequest
}

function describeError(code: string): ChallengeFailure {
  const safeCode = /^\d{6}$/.test(code) ? ` (${code})` : ''
  if (code === '110200') {
    return { message: `Verification is unavailable on this hostname${safeCode}.`, retryable: false }
  }
  if (code === '110100' || code === '110110' || code === '400020' || code === '400070') {
    return { message: `Verification configuration is unavailable${safeCode}.`, retryable: false }
  }
  if (code === '200500') {
    return { message: `The security check could not connect${safeCode}. Check your network or browser content settings.`, retryable: true }
  }
  return { message: `The security check did not complete${safeCode}.`, retryable: true }
}

export function AuthChallenge({ siteKey }: { siteKey?: string }) {
  const container = useRef<HTMLDivElement>(null)
  const [attempt, setAttempt] = useState(0)
  const [failure, setFailure] = useState<ChallengeFailure>()

  useEffect(() => {
    const mount = container.current
    if (!siteKey || !mount) return

    let active = true
    let removeWidget: (() => void) | undefined
    const showFailure = (message: string, retryable = true) => {
      if (active) setFailure({ message, retryable })
    }

    void loadTurnstile().then((turnstile) => {
      if (!active) return
      const widget = turnstile.render(mount, {
        sitekey: siteKey,
        theme: 'auto',
        retry: 'never',
        'refresh-expired': 'manual',
        'refresh-timeout': 'manual',
        callback: () => { if (active) setFailure(undefined) },
        'error-callback': (code) => {
          const problem = describeError(code)
          showFailure(problem.message, problem.retryable)
          return true
        },
        'expired-callback': () => showFailure('Verification expired.'),
        'timeout-callback': () => showFailure('Verification timed out.'),
        'unsupported-callback': () => showFailure('Use a current browser to complete verification.', false),
      })
      removeWidget = () => turnstile.remove(widget)
    }).catch(() => showFailure('Verification could not load. Check your connection.'))

    return () => {
      active = false
      removeWidget?.()
    }
  }, [siteKey, attempt])

  if (!siteKey) return null
  return (
    <>
      <div ref={container} />
      {failure && (
        <div className="space-y-2 text-sm">
          <p role="alert">{failure.message}{failure.retryable && attempt >= maxRetries ? ' Reload the page to try again.' : ''}</p>
          {failure.retryable && attempt < maxRetries && (
            <button
              className="underline underline-offset-4"
              type="button"
              onClick={() => {
                setFailure(undefined)
                setAttempt((count) => count + 1)
              }}
            >Retry verification</button>
          )}
        </div>
      )}
    </>
  )
}
