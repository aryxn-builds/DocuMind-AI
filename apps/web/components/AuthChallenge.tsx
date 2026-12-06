'use client'

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { SubmitButton } from './SubmitButton'

type Turnstile = {
  render: (container: HTMLElement, options: {
    sitekey: string
    theme: 'auto'
    retry: 'never'
    'refresh-expired': 'manual'
    'refresh-timeout': 'manual'
    'response-field': false
    callback: (token: string) => void
    'error-callback': (code: string) => boolean
    'expired-callback': () => void
    'timeout-callback': () => void
    'unsupported-callback': () => void
  }) => string
  remove: (widget: string) => void
}

type ChallengeFailure = { message: string; retryable: boolean }

const retryDelays = [1_000, 3_000]
const tokenLifetime = 290_000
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
  if (code === '110100' || code === '110110' || code === '400020' || code === '400021' || code === '400070') {
    return { message: `Verification configuration is unavailable${safeCode}.`, retryable: false }
  }
  if (code === '200100') {
    return { message: `Check your device clock and reload to retry verification${safeCode}.`, retryable: false }
  }
  if (code === '200500') {
    return { message: `The security check could not connect${safeCode}. Check your network or browser content settings.`, retryable: true }
  }
  return { message: `The security check did not complete${safeCode}.`, retryable: true }
}

export function AuthChallenge({
  siteKey,
  loadingText,
  children,
}: {
  siteKey?: string
  loadingText: string
  children: ReactNode
}) {
  const container = useRef<HTMLDivElement>(null)
  const response = useRef<HTMLInputElement>(null)
  const failures = useRef(0)
  const [attempt, setAttempt] = useState(0)
  const [ready, setReady] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [failure, setFailure] = useState<ChallengeFailure>()

  useEffect(() => {
    const mount = container.current
    const field = response.current
    const form = field?.form
    if (!siteKey || !mount || !field || !form) return

    let active = true
    let usable = true
    let expiresAt = 0
    let expiry: number | undefined
    let challengeTimer: number | undefined
    let retryTimer: number | undefined
    let widget: string | undefined
    let provider: Turnstile | undefined

    const restart = () => {
      setRetrying(false)
      setAttempt((value) => value + 1)
    }

    const invalidate = () => {
      usable = false
      field.value = ''
      setReady(false)
      window.clearTimeout(expiry)
      window.clearTimeout(challengeTimer)
    }

    const fail = (problem: ChallengeFailure) => {
      if (!active || !usable) return
      invalidate()
      setFailure(problem)
      const delay = problem.retryable ? retryDelays[failures.current] : undefined
      if (delay !== undefined) {
        failures.current += 1
        setRetrying(true)
        retryTimer = window.setTimeout(restart, delay)
      }
    }

    const expire = () => fail({ message: 'Verification expired.', retryable: true })

    const guardSubmit = (event: SubmitEvent) => {
      if (!usable || !field.value || Date.now() >= expiresAt) {
        event.preventDefault()
        event.stopImmediatePropagation()
        if (field.value) expire()
        return
      }
      usable = false
      setReady(false)
      window.clearTimeout(expiry)
      // Let the current form submission serialize the token before clearing it.
      retryTimer = window.setTimeout(() => {
        field.value = ''
        restart()
      }, 0)
    }

    form.addEventListener('submit', guardSubmit)
    void loadTurnstile().then((turnstile) => {
      if (!active) return
      provider = turnstile
      challengeTimer = window.setTimeout(() => {
        fail({ message: 'Verification timed out. Check your connection and try again.', retryable: true })
      }, 60_000)
      widget = turnstile.render(mount, {
        sitekey: siteKey,
        theme: 'auto',
        retry: 'never',
        'refresh-expired': 'manual',
        'refresh-timeout': 'manual',
        'response-field': false,
        callback: (token) => {
          if (!active || !usable || field.value || !token || token.length > 2048) return
          window.clearTimeout(challengeTimer)
          field.value = token
          expiresAt = Date.now() + tokenLifetime
          failures.current = 0
          setFailure(undefined)
          setReady(true)
          expiry = window.setTimeout(expire, tokenLifetime)
        },
        'error-callback': (code) => {
          fail(describeError(code))
          return true
        },
        'expired-callback': expire,
        'timeout-callback': () => fail({ message: 'Verification timed out.', retryable: true }),
        'unsupported-callback': () => fail({ message: 'Use a current browser to complete verification.', retryable: false }),
      })
    }).catch(() => fail({ message: 'Verification could not load. Check your connection.', retryable: true }))

    return () => {
      active = false
      field.value = ''
      window.clearTimeout(expiry)
      window.clearTimeout(challengeTimer)
      window.clearTimeout(retryTimer)
      form.removeEventListener('submit', guardSubmit)
      if (provider && widget !== undefined) provider.remove(widget)
    }
  }, [siteKey, attempt])

  return (
    <>
      <div ref={container} />
      <input ref={response} type="hidden" name="cf-turnstile-response" />
      {!siteKey && <p role="alert">Verification is currently unavailable.</p>}
      {failure && (
        <div className="space-y-2 text-sm">
          <p role="alert">{failure.message}{retrying ? ' Retrying verification.' : ''}</p>
          {failure.retryable && !retrying && (
            <button
              className="underline underline-offset-4"
              type="button"
              onClick={() => {
                failures.current = 0
                setFailure(undefined)
                setAttempt((value) => value + 1)
              }}
            >Retry verification</button>
          )}
        </div>
      )}
      <SubmitButton loadingText={loadingText} disabled={!siteKey || !ready}>{children}</SubmitButton>
    </>
  )
}
