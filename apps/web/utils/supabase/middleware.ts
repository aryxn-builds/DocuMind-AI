import { createServerClient } from '@supabase/ssr'
import { NextResponse, type NextRequest } from 'next/server'
import { recoveryCookie } from './email-auth'

export async function updateSession(request: NextRequest) {
  let response = NextResponse.next({ request })
  const supabase = createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
    {
      cookies: {
        getAll: () => request.cookies.getAll(),
        setAll(cookies) {
          cookies.forEach(({ name, value }) => request.cookies.set(name, value))
          response = NextResponse.next({ request })
          cookies.forEach(({ name, value, options }) => response.cookies.set(name, value, options))
        },
      },
    },
  )

  const { data } = await supabase.auth.getClaims()
  const path = request.nextUrl.pathname
  const claims = data?.claims
  const recovering = claims?.session_id && request.cookies.get(recoveryCookie)?.value === claims.session_id

  let destination: string | undefined
  if (!claims?.sub && (path === '/dashboard' || path.startsWith('/dashboard/'))) destination = '/login'
  else if (recovering && path !== '/reset-password') destination = '/reset-password'
  else if (claims?.sub && !recovering && ['/login', '/signup', '/forgot-password'].includes(path)) {
    destination = '/dashboard'
  }
  if (!destination) return response

  const redirect = NextResponse.redirect(new URL(destination, request.url))
  response.cookies.getAll().forEach(cookie => redirect.cookies.set(cookie))
  return redirect
}
