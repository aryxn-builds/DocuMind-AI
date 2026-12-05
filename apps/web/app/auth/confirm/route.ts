import { NextResponse } from 'next/server'
import { createClient } from '@/utils/supabase/server'
import { authOrigin, recoveryCookie } from '@/utils/supabase/email-auth'

const headers = {
  'Cache-Control': 'private, no-store',
  'Referrer-Policy': 'no-referrer',
  'X-Content-Type-Options': 'nosniff',
  'Content-Security-Policy': "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
}

function confirmation(type: unknown, token: unknown) {
  if ((type !== 'email' && type !== 'recovery') ||
      typeof token !== 'string' || !/^[A-Za-z0-9_-]{20,256}$/.test(token)) return null
  return { type, token_hash: token } as const
}

export function GET(request: Request) {
  const params = new URL(request.url).searchParams
  const input = confirmation(params.get('type'), params.get('token_hash'))
  if (!input) return new Response('This link is invalid or expired.', { status: 400, headers })
  const label = input.type === 'recovery' ? 'Continue to reset your password' : 'Verify your email'
  // Email scanners can fetch the URL without consuming the one-time token.
  return new Response(
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<title>DocuMind AI</title><main><h1>DocuMind AI</h1><form method="post" action="/auth/confirm">' +
    '<input type="hidden" name="token_hash" value="' + input.token_hash + '">' +
    '<input type="hidden" name="type" value="' + input.type + '"><button>' + label + '</button></form></main></html>',
    { headers: { ...headers, 'Content-Type': 'text/html; charset=utf-8' } },
  )
}

export async function POST(request: Request) {
  const origin = authOrigin()
  const submittedOrigin = request.headers.get('origin')
  // A no-referrer document can send a null Origin. Browsers still supply
  // Fetch Metadata, which distinguishes its form from a cross-site submission.
  const sameOrigin = submittedOrigin === origin ||
    ((submittedOrigin === null || submittedOrigin === 'null') && request.headers.get('sec-fetch-site') === 'same-origin')
  if (!sameOrigin || !request.headers.get('content-type')?.startsWith('application/x-www-form-urlencoded')) {
    return new Response('Invalid confirmation request.', { status: 400, headers })
  }
  const data = await request.formData()
  const input = confirmation(data.get('type'), data.get('token_hash'))
  const retry = input?.type === 'recovery' ? '/forgot-password' : '/verify-email'
  if (!input) return NextResponse.redirect(new URL(retry + '?error=expired', origin), 303)

  const supabase = await createClient()
  const { data: verified, error } = await supabase.auth.verifyOtp(input)
  if (error || !verified.session || !verified.user?.email_confirmed_at) {
    return NextResponse.redirect(new URL(retry + '?error=expired', origin), 303)
  }

  const destination = input.type === 'recovery' ? '/reset-password' : '/dashboard'
  const response = NextResponse.redirect(new URL(destination, origin), { status: 303, headers })
  if (input.type === 'recovery') {
    const { data: jwt } = await supabase.auth.getClaims(verified.session.access_token)
    if (!jwt?.claims.session_id) return NextResponse.redirect(new URL('/forgot-password?error=expired', origin), 303)
    response.cookies.set(recoveryCookie, jwt.claims.session_id, {
      httpOnly: true, secure: origin.startsWith('https://'), sameSite: 'lax', path: '/', maxAge: 600,
    })
  }
  return response
}
