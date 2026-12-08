import { createClient } from '@/utils/supabase/server'
import { redirect } from 'next/navigation'
import { DocumentWorkspaceClient } from '@/components/DocumentWorkspaceClient'

export default async function DocumentWorkspacePage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  const [{ id }, supabase] = await Promise.all([params, createClient()])

  // Use getUser() for secure Server-Side authentication verification
  const { data: { user }, error } = await supabase.auth.getUser()

  if (error || !user?.email_confirmed_at) {
    redirect('/login')
  }

  return (
    <DocumentWorkspaceClient
      key={`${user.id}:${id}`}
      documentId={id}
      userId={user.id}
    />
  )
}
