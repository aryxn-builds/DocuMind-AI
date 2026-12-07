'use client'

import { useState, useCallback, useEffect } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import { ChatHistorySidebar } from './ChatHistorySidebar'
import { ChatPanel } from './ChatPanel'
import { InferenceAuthorization } from './InferenceAuthorization'
import dynamic from 'next/dynamic'

import { ArrowLeft, FileText } from 'lucide-react'
import Link from 'next/link'
import { citationPage, physicalPage, type Citation } from '@/lib/citation-navigation'
import { createClient } from '@/utils/supabase/client'

const DocumentViewer = dynamic(() => import('./DocumentViewer').then(module => module.DocumentViewer), {
  loading: () => <p className="p-6 text-sm text-zinc-500">Loading document preview...</p>,
})

// Imported type shared with ChatHistorySidebar
export type Conversation = {
  id: string
  title: string
  document_id: string | null
  document_filename: string | null
  updated_at: string
}

interface WorkspaceRouteProps {
  documentId: string
  /** Passed from the server component by reading ?conversation= from the URL. */
  initialConversationId: string | null
}

export function DocumentWorkspaceClient({ userId, ...route }: WorkspaceRouteProps & { userId: string }) {
  const router = useRouter()
  const [accessToken, setAccessToken] = useState<string>()

  useEffect(() => {
    const supabase = createClient()
    const { data: { subscription } } = supabase.auth.onAuthStateChange((_event, session) => {
      if (session?.user.id === userId) {
        setAccessToken(session.access_token)
      } else {
        setAccessToken(undefined)
        router.replace('/login')
      }
    })
    return () => subscription.unsubscribe()
  }, [router, userId])

  if (!accessToken) return <p role="status" className="p-6 text-sm">Connecting to your workspace…</p>
  return <DocumentWorkspace {...route} accessToken={accessToken} />
}

function DocumentWorkspace({
  documentId,
  accessToken,
  initialConversationId,
}: WorkspaceRouteProps & { accessToken: string }) {
  const router = useRouter()
  const searchParams = useSearchParams()

  // Initialise from the URL param passed by the server — survives hard refresh.
  const [activeConversationId, setActiveConversationId] = useState<string | null>(
    initialConversationId
  )
  const [sidebarRefreshTrigger, setSidebarRefreshTrigger] = useState(0)

  const [metadata, setMetadata] = useState<{ token: string; pageCount: number | null; ready: boolean }>()
  const [navigation, setNavigation] = useState<{ token: string; page: number; revision: number }>()
  const [mobilePreviewOpen, setMobilePreviewOpen] = useState(false)
  const [mobileHistoryOpen, setMobileHistoryOpen] = useState(false)
  const [metadataAttempt, setMetadataAttempt] = useState(0)
  const [metadataError, setMetadataError] = useState(false)
  const pageCount = metadata?.token === accessToken ? metadata.pageCount : null
  const destination = navigation?.token === accessToken && pageCount !== null && navigation.page <= pageCount
    ? navigation
    : undefined

  useEffect(() => {
    const controller = new AbortController()
    const api = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
    async function loadPageCount() {
      try {
        const response = await fetch(`${api}/api/v1/documents/${documentId}`, {
          headers: { Authorization: `Bearer ${accessToken}` },
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(25_000)]),
        })
        if (!response.ok) throw new Error('Document metadata unavailable')
        const data = await response.json()
        if (!controller.signal.aborted) {
          setMetadataError(false)
          setMetadata({
            token: accessToken,
            ready: data?.status === "ready",
            pageCount: data?.file_type === 'application/pdf' ? physicalPage(data.page_count) : null,
          })
        }
      } catch {
        if (!controller.signal.aborted) {
          setMetadata({ token: accessToken, pageCount: null, ready: false })
          setMetadataError(true)
        }
      }
    }
    void loadPageCount()
    return () => controller.abort()
  }, [documentId, accessToken, metadataAttempt])

  function handleCitationSelected(citation: Citation) {
    const page = citationPage(citation, documentId, pageCount)
    if (page === null) return
    setNavigation(previous => ({ token: accessToken, page, revision: (previous?.revision ?? 0) + 1 }))
    setMobilePreviewOpen(true)
  }


  // Keep URL in sync whenever the active conversation changes.
  // This ensures the browser URL always reflects the current conversation so
  // a hard refresh or link-share restores the exact state.
  useEffect(() => {
    const current = searchParams.get('conversation')
    if (activeConversationId && current !== activeConversationId) {
      const params = new URLSearchParams(searchParams.toString())
      params.set('conversation', activeConversationId)
      router.replace(`?${params.toString()}`, { scroll: false })
    } else if (!activeConversationId && current) {
      const params = new URLSearchParams(searchParams.toString())
      params.delete('conversation')
      router.replace(`?${params.toString()}`, { scroll: false })
    }
  }, [activeConversationId, router, searchParams])

  /**
   * Called when the user clicks a conversation in the sidebar.
   *
   * If the conversation belongs to a different document, navigate to that
   * document's workspace with the conversation ID in the URL. The server
   * component at the destination will read the param and initialise the
   * correct conversation on mount.
   *
   * If the conversation belongs to the current document, just update local
   * state (the URL-sync effect above will update the URL accordingly).
   */
  const handleSelectConversation = useCallback(
    (conversation: Conversation) => {
      setMobileHistoryOpen(false)
      if (conversation.document_id && conversation.document_id !== documentId) {
        // Cross-document navigation — navigate to the other document's workspace.
        console.log(
          `[CHAT_HISTORY] cross_doc_navigate conversation_id=${conversation.id} ` +
            `from_document_id=${documentId} to_document_id=${conversation.document_id}`
        )
        router.push(
          `/dashboard/documents/${conversation.document_id}?conversation=${conversation.id}`
        )
      } else {
        // Same document — just switch conversation in place.
        console.log(
          `[CHAT_HISTORY] select_conversation conversation_id=${conversation.id} document_id=${documentId}`
        )
        setActiveConversationId(conversation.id)
      }
    },
    [documentId, router]
  )

  /**
   * "New Chat" clears the active conversation and removes ?conversation= from
   * the URL. No DB record is created until the first message is submitted.
   */
  const handleNewChat = useCallback(() => {
    console.log(`[CHAT_HISTORY] new_chat document_id=${documentId}`)
    setActiveConversationId(null)
    setMobileHistoryOpen(false)
  }, [documentId])

  /**
   * Called by ChatPanel after a new conversation row is created in the DB
   * (triggered by the first user message in a new chat).
   */
  const handleConversationCreated = useCallback((id: string) => {
    console.log(`[CHAT_HISTORY] conversation_created conversation_id=${id} document_id=${documentId}`)
    setActiveConversationId(id)
    setSidebarRefreshTrigger(prev => prev + 1)
  }, [documentId])

  const handleMessageSent = useCallback(() => {
    // Rely on local updates in the sidebar or just leave it until next load.
    // We intentionally do not refetch all conversations here to avoid duplicate requests.
  }, [])

  return (
    <div className="flex h-dvh w-full flex-col bg-zinc-50 dark:bg-zinc-950 font-sans selection:bg-zinc-200 dark:selection:bg-zinc-800">
      {/* Workspace Header */}
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-zinc-200 bg-white px-4 sm:px-6 dark:border-zinc-800 dark:bg-zinc-950">
        <div className="flex items-center gap-4">
          <Link
            href="/dashboard"
            aria-label="Back to dashboard"
            className="flex items-center justify-center w-8 h-8 rounded-full text-zinc-500 hover:text-zinc-900 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:text-zinc-100 dark:hover:bg-zinc-900 transition-colors"
          >
            <ArrowLeft className="w-5 h-5" />
          </Link>
          <div className="h-4 w-px bg-zinc-200 dark:bg-zinc-800 hidden sm:block"></div>
          <div className="flex items-center gap-2">
            <div className="w-6 h-6 rounded bg-zinc-100 dark:bg-zinc-900 flex items-center justify-center">
              <FileText className="w-3.5 h-3.5 text-zinc-500" />
            </div>
            <span className="font-medium text-sm text-zinc-900 dark:text-zinc-100 truncate max-w-[150px] sm:max-w-xs">
              Document Workspace
            </span>
          </div>
        </div>
        <div className="flex gap-3 text-sm lg:hidden">
          <button type="button" aria-expanded={mobileHistoryOpen} aria-controls="workspace-history"
            onClick={() => { setMobileHistoryOpen(value => !value); setMobilePreviewOpen(false) }}>Chats</button>
          <button type="button" aria-expanded={mobilePreviewOpen} aria-controls="workspace-preview"
            onClick={() => { setMobilePreviewOpen(value => !value); setMobileHistoryOpen(false) }}>Preview</button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Chat History Sidebar */}
        <div id="workspace-history" className={`${mobileHistoryOpen ? 'absolute top-14 bottom-0 left-0 z-30 block bg-white dark:bg-zinc-950' : 'hidden'} lg:static lg:block`}>
          <ChatHistorySidebar
            accessToken={accessToken}
            activeConversationId={activeConversationId}
            onSelectConversation={handleSelectConversation}
            onNewChat={handleNewChat}
            refreshTrigger={sidebarRefreshTrigger}
          />
        </div>

        {/* Document Viewer Side */}
        <div id="workspace-preview" className={`${mobilePreviewOpen ? 'absolute inset-x-0 top-14 bottom-0 z-20 flex' : 'hidden'} flex-1 flex-col border-r border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-950 lg:relative lg:inset-auto lg:z-auto lg:flex`}>
          <button type="button" className="self-end px-4 py-2 text-sm lg:hidden" onClick={() => setMobilePreviewOpen(false)}>
            Back to chat
          </button>
          <div className="relative flex-1">
            <DocumentViewer documentId={documentId} accessToken={accessToken} navigation={destination} />
          </div>
        </div>

        {/* AI Chat Side */}
        <div className="w-full min-w-0 lg:w-[450px] xl:w-[500px] flex flex-col bg-white dark:bg-zinc-950 h-full relative z-10 shadow-[-4px_0_24px_-12px_rgba(0,0,0,0.1)] dark:shadow-[-4px_0_24px_-12px_rgba(0,0,0,0.5)]">
          {metadataError && (
            <p role="alert" className="p-3 text-sm">Document status could not be loaded.{' '}
              <button type="button" className="underline" onClick={() => {
                setMetadataError(false)
                setMetadataAttempt(value => value + 1)
              }}>Retry document status</button>
            </p>
          )}
          <InferenceAuthorization />
          <ChatPanel
            documentId={documentId}
            accessToken={accessToken}
            activeConversationId={activeConversationId}
            onConversationCreated={handleConversationCreated}
            onMessageSent={handleMessageSent}
            onCitationSelected={handleCitationSelected}
            pageCount={pageCount}
            documentReady={metadata?.token === accessToken && metadata.ready}
          />
        </div>
      </div>
    </div>
  )
}
