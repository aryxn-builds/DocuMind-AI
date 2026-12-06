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
