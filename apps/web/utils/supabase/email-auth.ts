import type { AuthError } from '@supabase/supabase-js'

const configuredSite = process.env.DOCUMIND_AUTH_SITE_URL
export const publicDemoAvailable = process.env.DOCUMIND_PUBLIC_DEMO === 'true'
export const signupAvailable =
  process.env.DOCUMIND_PUBLIC_SIGNUP === 'true' &&
  Boolean(configuredSite && process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY)
export const recoveryCookie = 'documind-recovery'
export const minimumPasswordLength = 12
export const captchaRequired = Boolean(process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY)

export function authOrigin() {
  if (configuredSite) return new URL(configuredSite).origin
  if (process.env.NODE_ENV !== 'production') return 'http://localhost:3000'
  return 'https://documind-ai-alpha-six.vercel.app'
}

export function readEmail(formData: FormData) {
  const email = formData.get('email')
  return typeof email === 'string' && email.length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())
    ? email.trim()
    : null
}

export function captchaToken(formData: FormData) {
  const token = formData.get('cf-turnstile-response')
  return typeof token === 'string' && token.length <= 2048 ? token : undefined
}

export function newPassword(formData: FormData) {
  const value = formData.get('password')
  return typeof value === 'string' && value.length >= minimumPasswordLength && value.length <= 128 ? value : null
}

type EmailAuthOperation = 'signup' | 'resend' | 'recovery'

export function emailAuthFeedback(operation: EmailAuthOperation, error: AuthError | null) {
  if (!error) return 'message=requested'

  const code = error.code && /^[a-z][a-z0-9_]{0,63}$/.test(error.code)
    ? error.code
    : 'unknown'
  console.warn('auth.email_request_failed', { operation, code, status: error.status })

  switch (code) {
    case 'captcha_failed':
      return 'error=captcha'
    case 'signup_disabled':
    case 'email_provider_disabled':
      return 'error=unavailable'
    case 'over_request_rate_limit':
      return 'error=rate-limit'
    default:
      // Delivery, address-specific throttles and identity errors can reveal account
      // state. Match the response used when Auth accepts the request.
      return 'message=requested'
  }
}
