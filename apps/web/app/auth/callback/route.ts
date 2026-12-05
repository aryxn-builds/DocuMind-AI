import { NextResponse } from 'next/server'
import { createClient } from '@/utils/supabase/server'
import { authOrigin, recoveryCookie } from '@/utils/supabase/email-auth'

export async function GET(request: Request) {
  const params = new URL(request.url).searchParams
  const code = params.get('code')
  const origin = authOrigin()
  const recovery = params.get('next') === '/reset-password'
  if (code) {
    const supabase = await createClient()
    const { data, error } = await supabase.auth.exchangeCodeForSession(code)
    if (!error && data.user?.email_confirmed_at && !recovery) {
      const response = NextResponse.redirect(new URL('/dashboard', origin))
      response.cookies.delete(recoveryCookie)
      return response
    }
    if (recovery && data.session) await supabase.auth.signOut({ scope: 'local' })
  }
  const path = recovery ? '/forgot-password?error=expired' : '/login?error=expired'
  return NextResponse.redirect(new URL(path, origin))
}
