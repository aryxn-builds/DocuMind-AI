'use client'

import { useEffect, useRef, useState } from 'react'
import Script from 'next/script'

type Turnstile = {
  render: (container: HTMLElement, options: { sitekey: string; theme: 'auto' }) => string
  remove: (widget: string) => void
}

export function AuthChallenge({ siteKey }: { siteKey?: string }) {
  const container = useRef<HTMLDivElement>(null)
  const [ready, setReady] = useState(false)
  const [unavailable, setUnavailable] = useState(false)

  useEffect(() => {
    if (!siteKey || !ready || !container.current) return
    const turnstile = (window as Window & { turnstile?: Turnstile }).turnstile
    if (!turnstile) return
    const widget = turnstile.render(container.current, { sitekey: siteKey, theme: 'auto' })
    return () => turnstile.remove(widget)
  }, [siteKey, ready])

  if (!siteKey) return null
  return (
    <>
      <Script
        src="https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
        strategy="afterInteractive"
        onReady={() => setReady(true)}
        onError={() => setUnavailable(true)}
      />
      <div ref={container} />
      {unavailable && <p role="alert" className="text-sm">Verification could not load. Refresh to try again.</p>}
    </>
  )
}
