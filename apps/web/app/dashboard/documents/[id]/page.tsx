import { createClient } from '@/utils/supabase/server'
import { redirect } from 'next/navigation'
import { DocumentWorkspaceClient } from '@/components/DocumentWorkspaceClient'

export default async function DocumentWorkspacePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>
  searchParams: Promise<{ conversation?: string }>
}) {
  const { id } = await params
  const { conversation: conversationId } = await searchParams

  const supabase = await createClient()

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
      initialConversationId={conversationId ?? null}
    />
  )
}
