'use server'

import { revalidatePath } from 'next/cache'
import { redirect } from 'next/navigation'
import { cookies } from 'next/headers'
import { createClient } from '@/utils/supabase/server'
import {
  authOrigin,
  captchaRequired,
  captchaToken,
  emailAuthFeedback,
  newPassword,
  readEmail,
  recoveryCookie,
  signupAvailable,
} from '@/utils/supabase/email-auth'

export async function login(formData: FormData) {
  const email = readEmail(formData)
  const password = formData.get('password')
  const token = captchaToken(formData)
  if (!email || typeof password !== 'string' || !password || password.length > 128) {
    redirect('/login?error=credentials')
  }
  if (captchaRequired && !token) redirect('/login?error=captcha')

  const supabase = await createClient()
  const { error } = await supabase.auth.signInWithPassword({
    email, password, options: { captchaToken: token },
  })
  if (error?.code === 'captcha_failed') redirect('/login?error=captcha')
  if (error) redirect('/login?error=credentials')

  const store = await cookies()
  store.delete(recoveryCookie)
  revalidatePath('/', 'layout')
  redirect('/dashboard')
}

export async function signup(formData: FormData) {
  if (!signupAvailable) redirect('/signup?error=closed')
  const email = readEmail(formData)
  const password = newPassword(formData)
  const token = captchaToken(formData)
  const fullName = formData.get('fullName')
  if (!email || !password || !token || typeof fullName !== 'string' || !fullName.trim() || fullName.length > 120) {
    redirect('/signup?error=invalid')
  }
  const supabase = await createClient()
  const { data, error } = await supabase.auth.signUp({
    email, password,
    options: {
      captchaToken: token,
      emailRedirectTo: authOrigin() + '/auth/callback',
      data: { full_name: fullName.trim() },
    },
  })
  // Public registration requires an independently verified address.
  if (!error && data.session) await supabase.auth.signOut({ scope: 'local' })
  const feedback = emailAuthFeedback('signup', error)
  if (feedback === 'error=captcha') return 'captcha' as const
  redirect('/signup?' + feedback)
}

export async function resendVerification(formData: FormData) {
  if (!signupAvailable) redirect('/verify-email?error=closed')
  const email = readEmail(formData)
  const token = captchaToken(formData)
  if (!email || !token) redirect('/verify-email?error=invalid')
  const supabase = await createClient()
  const { error } = await supabase.auth.resend({
    type: 'signup', email,
    options: { captchaToken: token, emailRedirectTo: authOrigin() + '/auth/callback' },
  })
  redirect('/verify-email?' + emailAuthFeedback('resend', error))
}

export async function signout() {
  const supabase = await createClient()
  await supabase.auth.signOut({ scope: 'local' })
  const store = await cookies()
  store.delete(recoveryCookie)
  redirect('/login')
}

export async function forgotPassword(formData: FormData) {
  const email = readEmail(formData)
  const token = captchaToken(formData)
  if (captchaRequired && !token) redirect('/forgot-password?error=captcha')
  if (!email) redirect('/forgot-password?error=invalid')
  const supabase = await createClient()
  const { error } = await supabase.auth.resetPasswordForEmail(email, {
    captchaToken: token,
    redirectTo: authOrigin() + '/auth/callback?next=/reset-password',
  })
  redirect('/forgot-password?' + emailAuthFeedback('recovery', error))
}

export async function resetPassword(formData: FormData) {
  const password = newPassword(formData)
  if (!password || password !== formData.get('confirmPassword')) redirect('/reset-password?error=password')

  const supabase = await createClient()
  const { data, error: claimsError } = await supabase.auth.getClaims()
  const store = await cookies()
  const session = data?.claims.session_id
  if (claimsError || !session || store.get(recoveryCookie)?.value !== session) {
    redirect('/forgot-password')
  }
  const { error } = await supabase.auth.updateUser({ password })
  if (error) redirect('/reset-password?error=failed')

  await supabase.auth.signOut()
  store.delete(recoveryCookie)
  redirect('/login?message=password-updated')
}
