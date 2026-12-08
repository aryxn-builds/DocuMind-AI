'use client'

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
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
    'error-callback': (code: string | number) => boolean
    'before-interactive-callback': () => void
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
  action,
  siteKey,
  loadingText,
  submitText,
  className,
  children,
}: {
  action: (formData: FormData) => Promise<'captcha' | void>
  siteKey?: string
  loadingText: string
  submitText: string
  className: string
  children: ReactNode
}) {
  const container = useRef<HTMLDivElement>(null)
  const token = useRef<{ value: string; expiresAt: number } | null>(null)
  const submitting = useRef(false)
  const failures = useRef(0)
  const [attempt, setAttempt] = useState(0)
  const [ready, setReady] = useState(false)
  const [pending, setPending] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [failure, setFailure] = useState<ChallengeFailure>()
  const [submitError, setSubmitError] = useState<string>()

  useEffect(() => {
    const mount = container.current
    if (!siteKey || !mount) return

    let active = true
    let usable = true
    let issued = false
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
      token.current = null
      setReady(false)
      window.clearTimeout(expiry)
      window.clearTimeout(challengeTimer)
    }

    const fail = (problem: ChallengeFailure) => {
      if (!active || !usable || (issued && !token.current)) return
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
        callback: (value) => {
          if (!active || !usable || issued || !value || value.length > 2048) return
          window.clearTimeout(challengeTimer)
          issued = true
          token.current = { value, expiresAt: Date.now() + tokenLifetime }
          failures.current = 0
          setFailure(undefined)
          setReady(true)
          expiry = window.setTimeout(expire, tokenLifetime)
        },
        'error-callback': (code) => {
          fail(describeError(String(code)))
          return true
        },
        'before-interactive-callback': () => window.clearTimeout(challengeTimer),
        'expired-callback': expire,
        'timeout-callback': () => fail({ message: 'Verification timed out.', retryable: true }),
        'unsupported-callback': () => fail({ message: 'Use a current browser to complete verification.', retryable: false }),
      })
    }).catch(() => fail({ message: 'Verification could not load. Check your connection.', retryable: true }))

    return () => {
      active = false
      token.current = null
      window.clearTimeout(expiry)
      window.clearTimeout(challengeTimer)
      window.clearTimeout(retryTimer)
      if (provider && widget !== undefined) provider.remove(widget)
    }
  }, [siteKey, attempt])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const challenge = token.current
    if (!challenge || submitting.current) return

    token.current = null
    setReady(false)
    if (Date.now() >= challenge.expiresAt) {
      setAttempt((value) => value + 1)
      return
    }

    const form = event.currentTarget
    submitting.current = true
    setPending(true)
    setSubmitError(undefined)
    try {
      const formData = new FormData(form)
      formData.set('cf-turnstile-response', challenge.value)
      if (await action(formData) === 'captcha') {
        setSubmitError('Verification was rejected. Complete the new challenge and try again.')
      } else {
        form.reset()
      }
    } catch {
      setSubmitError('The request could not be completed. Complete the new challenge and try again.')
    } finally {
      submitting.current = false
      setPending(false)
      setAttempt((value) => value + 1)
    }
  }

  return (
    <form method="post" onSubmit={submit} className={className}>
      {children}
      <div ref={container} />
      {submitError && <p role="alert" className="text-sm">{submitError}</p>}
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
      <SubmitButton loadingText={loadingText} disabled={!siteKey || !ready || pending}>
        {pending ? loadingText : submitText}
      </SubmitButton>
    </form>
  )
}
