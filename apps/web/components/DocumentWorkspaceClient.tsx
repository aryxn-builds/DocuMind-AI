'use client'

import { readWithRecovery } from '@/lib/read-with-recovery'

import { useCallback, useEffect, useState, useSyncExternalStore, useTransition } from 'react'
import { useRouter } from 'next/navigation'
import dynamic from 'next/dynamic'
import { ArrowLeft, FileText } from 'lucide-react'
import { ChatHistorySidebar } from './ChatHistorySidebar'
import { ChatPanel } from './ChatPanel'
import { InferenceAuthorization } from './InferenceAuthorization'
import { WorkspaceLink } from './WorkspaceLink'
import { citationPage, physicalPage, type Citation } from '@/lib/citation-navigation'
import { createClient } from '@/utils/supabase/client'

const api = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
const desktopQuery = '(min-width: 1024px)'
const DocumentViewer = dynamic(() => import('./DocumentViewer').then(module => module.DocumentViewer), {
  loading: () => <p role="status" className="p-6 text-sm text-zinc-500">Loading document preview…</p>,
})

function subscribeToViewport(notify: () => void) {
  const query = window.matchMedia(desktopQuery)
  query.addEventListener('change', notify)
  return () => query.removeEventListener('change', notify)
}

export type Conversation = {
  id: string
  title: string
  document_id: string | null
  document_filename: string | null
  updated_at: string
}

type MobilePanel = 'history' | 'preview' | null

function updateConversationUrl(id: string | null, mode: 'push' | 'replace') {
  const url = new URL(window.location.href)
  if (url.searchParams.get('conversation') === id) return
  if (id) url.searchParams.set('conversation', id)
  else url.searchParams.delete('conversation')
  if (mode === 'replace') window.history.replaceState(null, '', url)
  else window.history.pushState(null, '', url)
}

export function DocumentWorkspaceClient({ userId, documentId }: { userId: string; documentId: string }) {
  const router = useRouter()
  const [accessToken, setAccessToken] = useState<string>()

  useEffect(() => {
    const { data: { subscription } } = createClient().auth.onAuthStateChange((_event, session) => {
      setAccessToken(session?.user.id === userId ? session.access_token : undefined)
      if (session?.user.id !== userId) router.replace('/login')
    })
    return () => subscription.unsubscribe()
  }, [router, userId])

  return (
    <div className="relative flex h-dvh w-full flex-col overflow-hidden bg-zinc-50 dark:bg-zinc-950 font-sans selection:bg-zinc-200 dark:selection:bg-zinc-800">
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-zinc-200 bg-white px-4 sm:px-6 dark:border-zinc-800 dark:bg-zinc-950">
        <div className="flex min-w-0 items-center gap-4 pr-32 lg:pr-0">
          <WorkspaceLink href="/dashboard" aria-label="Back to dashboard" feedback="Loading dashboard…"
            className="relative flex items-center justify-center w-8 h-8 rounded-full text-zinc-500 hover:text-zinc-900 hover:bg-zinc-100 active:bg-zinc-200 dark:text-zinc-400 dark:hover:text-zinc-100 dark:hover:bg-zinc-900 transition-colors">
            <ArrowLeft className="w-5 h-5" />
          </WorkspaceLink>
          <div className="h-4 w-px bg-zinc-200 dark:bg-zinc-800 hidden sm:block" />
          <div className="flex min-w-0 items-center gap-2">
            <div className="w-6 h-6 shrink-0 rounded bg-zinc-100 dark:bg-zinc-900 flex items-center justify-center">
              <FileText className="w-3.5 h-3.5 text-zinc-500" />
            </div>
            <span className="font-medium text-sm text-zinc-900 dark:text-zinc-100 truncate max-w-[150px] sm:max-w-xs">
              Document Workspace
            </span>
          </div>
        </div>
      </header>
      {accessToken
        ? <DocumentWorkspace key={accessToken} documentId={documentId} accessToken={accessToken} />
        : <p role="status" className="p-6 text-sm">Connecting to your workspace…</p>}
    </div>
  )
}

function DocumentWorkspace({ documentId, accessToken }: { documentId: string; accessToken: string }) {
  const router = useRouter()
  const [isNavigating, startNavigation] = useTransition()
  const [activeConversationId, setActiveConversationId] = useState(() => new URLSearchParams(window.location.search).get('conversation'))
  const [sidebarRefreshTrigger, setSidebarRefreshTrigger] = useState(0)
  const [authorizationRevision, setAuthorizationRevision] = useState(0)
  const [metadata, setMetadata] = useState<{ pageCount: number | null; ready: boolean; fileType: string }>()
  const [navigation, setNavigation] = useState<{ page: number; revision: number }>()
  const [mobilePanel, setMobilePanel] = useState<MobilePanel>(null)
  const [openedPanels, setOpenedPanels] = useState({ history: false, preview: false })
  const [metadataAttempt, setMetadataAttempt] = useState(0)
  const [metadataError, setMetadataError] = useState(false)
  const desktop = useSyncExternalStore(subscribeToViewport, () => window.matchMedia(desktopQuery).matches, () => false)
  const pageCount = metadata?.pageCount ?? null

  useEffect(() => {
    const controller = new AbortController()
    async function loadMetadata() {
      try {
        const response = await readWithRecovery(`${api}/api/v1/documents/${documentId}`, {
          headers: { Authorization: `Bearer ${accessToken}` },
          signal: controller.signal,
          cache: 'no-store',
        })
        if (!response.ok) throw new Error('Document metadata unavailable')
        const data = await response.json()
        if (!controller.signal.aborted) {
          setMetadataError(false)
          setMetadata({ ready: data.status === 'ready', fileType: data.file_type,
            pageCount: data.file_type === 'application/pdf' ? physicalPage(data.page_count) : null })
        }
      } catch {
        if (!controller.signal.aborted) {
          setMetadata(undefined)
          setMetadataError(true)
        }
      }
    }
    void loadMetadata()
    return () => controller.abort()
  }, [documentId, accessToken, metadataAttempt])

  useEffect(() => {
    const sync = () => {
      if (window.location.pathname !== `/dashboard/documents/${documentId}`) return
      setActiveConversationId(new URLSearchParams(window.location.search).get('conversation'))
      setMobilePanel(null)
    }
    window.addEventListener('popstate', sync)
    return () => window.removeEventListener('popstate', sync)
  }, [documentId])

  const openPanel = useCallback((panel: Exclude<MobilePanel, null>) => {
    setMobilePanel(panel)
    setOpenedPanels(prev => prev[panel] ? prev : { ...prev, [panel]: true })
  }, [])

  const handleCitationSelected = useCallback((citation: Citation) => {
    const page = citationPage(citation, documentId, pageCount)
    if (page === null) return
    setNavigation(previous => ({ page, revision: (previous?.revision ?? 0) + 1 }))
    if (!desktop) openPanel('preview')
  }, [desktop, documentId, openPanel, pageCount])

  const handleSelectConversation = useCallback((conversation: Conversation) => {
    setMobilePanel(null)
    const destination = conversation.document_id
    if (destination && destination !== documentId) {
      const query = new URLSearchParams({ conversation: conversation.id })
      startNavigation(() => router.push(`/dashboard/documents/${encodeURIComponent(destination)}?${query}`))
    } else {
      setActiveConversationId(conversation.id)
      updateConversationUrl(conversation.id, 'push')
    }
  }, [documentId, router])

  const handleNewChat = useCallback(() => {
    setActiveConversationId(null)
    setMobilePanel(null)
    updateConversationUrl(null, 'push')
  }, [])

  const handleConversationCreated = useCallback((id: string) => {
    setActiveConversationId(id)
    updateConversationUrl(id, 'replace')
    setSidebarRefreshTrigger(prev => prev + 1)
  }, [])

  const handleRevocation = useCallback(() => setAuthorizationRevision(value => value + 1), [])

  return (
    <>
      <div className="absolute right-4 top-0 z-10 flex h-14 items-center gap-3 text-sm sm:right-6 lg:hidden">
        <button type="button" aria-expanded={mobilePanel === 'history'} aria-controls="workspace-history"
          onClick={() => mobilePanel === 'history' ? setMobilePanel(null) : openPanel('history')}>Chats</button>
        <button type="button" aria-expanded={mobilePanel === 'preview'} aria-controls="workspace-preview"
          onClick={() => mobilePanel === 'preview' ? setMobilePanel(null) : openPanel('preview')}>Preview</button>
      </div>
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div id="workspace-history" className={`${mobilePanel === 'history' ? 'absolute top-14 bottom-0 left-0 z-30 block bg-white dark:bg-zinc-950' : 'hidden'} lg:static lg:block shrink-0 min-h-0`}>
          {(desktop || openedPanels.history) && <ChatHistorySidebar
            accessToken={accessToken}
            activeConversationId={activeConversationId}
            onSelectConversation={handleSelectConversation}
            onNewChat={handleNewChat}
            refreshTrigger={sidebarRefreshTrigger + authorizationRevision}
          />}
        </div>

        <div id="workspace-preview" className={`${mobilePanel === 'preview' ? 'absolute inset-x-0 top-14 bottom-0 z-20 flex' : 'hidden'} min-w-0 min-h-0 flex-1 flex-col border-r border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-950 lg:relative lg:inset-auto lg:z-auto lg:flex`}>
          <button type="button" className="self-end px-4 py-2 text-sm lg:hidden" onClick={() => setMobilePanel(null)}>Back to chat</button>
          <div className="relative min-h-0 flex-1 overflow-hidden">
            {(desktop || openedPanels.preview) && <DocumentViewer documentId={documentId} accessToken={accessToken} fileType={metadata?.fileType} navigation={navigation} />}
          </div>
        </div>

        <div className="w-full min-w-0 min-h-0 lg:w-[450px] xl:w-[500px] lg:shrink-0 flex flex-col overflow-hidden bg-white dark:bg-zinc-950 h-full relative z-10 shadow-[-4px_0_24px_-12px_rgba(0,0,0,0.1)] dark:shadow-[-4px_0_24px_-12px_rgba(0,0,0,0.5)]">
          {isNavigating && <p role="status" className="p-3 text-sm">Opening workspace…</p>}
          {metadataError && (
            <p role="alert" className="p-3 text-sm">Document status could not be loaded.{' '}
              <button type="button" className="underline" onClick={() => {
                setMetadataError(false)
                setMetadataAttempt(value => value + 1)
              }}>Retry document status</button>
            </p>
          )}
          <InferenceAuthorization accessToken={accessToken} onRevoked={handleRevocation} />
          <ChatPanel
            key={authorizationRevision}
            documentId={documentId}
            accessToken={accessToken}
            activeConversationId={activeConversationId}
            onConversationCreated={handleConversationCreated}
            onCitationSelected={handleCitationSelected}
            pageCount={pageCount}
            documentReady={metadata?.ready === true}
          />
        </div>
      </div>
    </>
  )
}
