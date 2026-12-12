'use client'

import { readWithRecovery } from '@/lib/read-with-recovery'

import { lazy, Suspense, useState, useEffect, useRef, useCallback } from 'react'
import { Sparkles, Send, Bot, AlertCircle } from 'lucide-react'

import { citationPage, physicalPage, type Citation } from '@/lib/citation-navigation'

type Message = {
  id?: string
  role: 'user' | 'assistant'
  content: string
  citations?: Citation[]
}

const EMPTY_MESSAGES: Message[] = []
const historyTtl = 15_000
const AssistantMarkdown = lazy(() => import('./AssistantMarkdown').then(module => ({ default: module.AssistantMarkdown })))

interface ChatPanelProps {
  documentId: string
  accessToken: string
  activeConversationId: string | null
  onConversationCreated: (id: string) => void
  onCitationSelected: (citation: Citation) => void
  pageCount: number | null
  documentReady: boolean
}

// ---------------------------------------------------------------------------
// SSE Parser — handles arbitrary TCP chunk boundaries.
//
// Maintains a mutable buffer and extracts complete SSE frames delimited by
// "\n\n" (or "\r\n\r\n"). Only complete frames are returned; leftover bytes
// stay in the buffer for the next call.
//
// Returns an array of parsed { type, content, citations, error } objects.
// Returns null entries for unrecognised / keepalive frames (caller ignores them).
// ---------------------------------------------------------------------------
const progressLabels = {
  searching: 'Searching document evidence',
  generating: 'Generating response',
  verifying: 'Verifying citations',
} as const

type ProgressStage = keyof typeof progressLabels

type SseEvent =
  | { kind: 'chunk'; content: string }
  | { kind: 'citations'; citations: Citation[] }
  | { kind: 'progress'; stage: ProgressStage }
  | { kind: 'done' }
  | { kind: 'error'; message: string; retryAfter: number }

function retrySeconds(value: unknown): number {
  return typeof value === 'number' && Number.isInteger(value) && value > 0 && value <= 86400 ? value : 0
}

function extractSseEvents(buf: string): { events: SseEvent[]; remaining: string } {
  const events: SseEvent[] = []

  // Normalise line endings so both \r\n and \n work.
  let buffer = buf.replace(/\r\n/g, '\n')

  // Frames are delimited by a blank line (\n\n).
  let boundary = buffer.indexOf('\n\n')
  while (boundary !== -1) {
    const frame = buffer.slice(0, boundary)
    buffer = buffer.slice(boundary + 2)

    // A frame may contain multiple lines; pick out "data: …" lines.
    for (const line of frame.split('\n')) {
      if (!line.startsWith('data: ')) continue

      const raw = line.slice(6).trim()

      // Sentinel
      if (raw === '[DONE]') {
        events.push({ kind: 'done' })
        break
      }

      // Keepalive / comment
      if (raw === '' || raw.startsWith(':')) continue

      try {
        const parsed = JSON.parse(raw)

        if (parsed.type === 'citations' && Array.isArray(parsed.citations)) {
          events.push({ kind: 'citations', citations: parsed.citations as Citation[] })
        } else if (parsed.type === 'progress' && Object.hasOwn(progressLabels, parsed.stage)) {
          events.push({ kind: 'progress', stage: parsed.stage as ProgressStage })
        } else if (parsed.error) {
          events.push({ kind: 'error', message: String(parsed.error), retryAfter: retrySeconds(parsed.retry_after) })
        } else if (parsed.type === 'chunk' || parsed.content !== undefined) {
          // Backend emits { type: "chunk", content: "..." }
          const content = String(parsed.content ?? '')
          if (content) events.push({ kind: 'chunk', content })
        }
        // Unknown type shapes are silently ignored — they don't kill the stream.
      } catch {
        // JSON.parse failure on an individual frame is non-fatal.
        // The frame may be incomplete (shouldn't happen because we only process
        // frames past a \n\n boundary, but be defensive).
        console.warn('[SSE_PARSER] Could not parse response frame')
      }
    }

    boundary = buffer.indexOf('\n\n')
  }

  return { events, remaining: buffer }
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------
export function ChatPanel({
  documentId,
  accessToken,
  activeConversationId,
  onConversationCreated,
  onCitationSelected,
  pageCount,
  documentReady,
}: ChatPanelProps) {
  const [thread, setThread] = useState<{ id: string; messages: Message[] }>()
  const history = useRef(new Map<string, { messages: Message[]; expiresAt: number }>())
  const messages = thread?.id === activeConversationId ? thread.messages : EMPTY_MESSAGES
  const [input, setInput] = useState('')
  const [composerError, setComposerError] = useState('')
  const [retry, setRetry] = useState<{ until: number; seconds: number } | null>(null)
  useEffect(() => {
    if (!retry) return
    const timer = setTimeout(() => setRetry(null), Math.max(0, retry.until - Date.now()))
    return () => clearTimeout(timer)
  }, [retry])
  const [historyFailure, setHistoryFailure] = useState<string | null>(null)
  const [historyAttempt, setHistoryAttempt] = useState(0)
  const [isStreaming, setIsStreaming] = useState(false)
  const [progress, setProgress] = useState('Connecting')
  const streamAbort = useRef<AbortController | null>(null)
  const streamConversation = useRef<string | null>(null)
  const selectedConversation = useRef(activeConversationId)
  useEffect(() => () => streamAbort.current?.abort(), [])
  const [autoScroll, setAutoScroll] = useState(true)
  const [answerDepth, setAnswerDepth] = useState<'low' | 'medium' | 'high'>('medium')
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const chatContainerRef = useRef<HTMLDivElement>(null)

  // Keep a ref to the latest token so the conversation-load effect can check
  // whether a stream is currently active before overwriting React state.
  const isStreamingRef = useRef(false)

  // Track the ID of the conversation whose messages are currently loaded in state.
  // This prevents redundant/stale GET requests from wiping in-flight or streaming messages.
  const loadedConversationIdRef = useRef<string | null>(null)

  // Keep a stable ref to the access token so async callbacks always have the
  // latest value without needing to be in the dependency array.
  const accessTokenRef = useRef(accessToken)
  useEffect(() => {
    accessTokenRef.current = accessToken
  }, [accessToken])

  const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
  const historyLoading = activeConversationId !== null && thread?.id !== activeConversationId
    && historyFailure !== activeConversationId
  const composerReady = documentReady && (!activeConversationId || thread?.id === activeConversationId)

  useEffect(() => {
    selectedConversation.current = activeConversationId
    if (streamAbort.current && streamConversation.current !== activeConversationId) streamAbort.current.abort()
  }, [activeConversationId])

  // ---------------------------------------------------------------------------
  // Auto-scroll
  // ---------------------------------------------------------------------------
  const handleScroll = () => {
    if (chatContainerRef.current) {
      const { scrollTop, scrollHeight, clientHeight } = chatContainerRef.current
      setAutoScroll(scrollHeight - scrollTop - clientHeight < 100)
    }
  }

  useEffect(() => {
    if (autoScroll) {
      messagesEndRef.current?.scrollIntoView({ behavior: isStreamingRef.current ? 'instant' : 'smooth' })
    }
  }, [messages, autoScroll])

  // ---------------------------------------------------------------------------
  // Load conversation history
  //
  // Guard: if a stream is currently active for this conversation, skip the
  // setMessages call. The stream owns the state until it completes.
  // ---------------------------------------------------------------------------
  useEffect(() => {
    if (!activeConversationId) {
      loadedConversationIdRef.current = null
      return
    }

    // Guard: If this conversation is already loaded or is currently being created/streamed locally,
    // do not trigger a stale network fetch that would overwrite client state.
    if (loadedConversationIdRef.current === activeConversationId) {
      return
    }

    const cached = history.current.get(activeConversationId)
    if (cached && cached.expiresAt > Date.now()) {
      loadedConversationIdRef.current = activeConversationId
      setThread({ id: activeConversationId, messages: cached.messages })
      return
    }

    const abortController = new AbortController()

    const fetchConversation = async () => {
      try {
        const res = await readWithRecovery(`${API_URL}/api/v1/conversations/${activeConversationId}`, {
          headers: { Authorization: `Bearer ${accessTokenRef.current}` },
          signal: abortController.signal,
          cache: 'no-store',
        })

        if (res.ok) {
          const data: { document_id: string | null; messages: Message[] } = await res.json()
          if (abortController.signal.aborted) return
          if (data.document_id && data.document_id !== documentId) throw new Error('Conversation does not belong to this document')
          const messages = data.messages || []
          const oldest = history.current.keys().next().value
          if (history.current.size >= 8 && oldest) history.current.delete(oldest)
          history.current.set(activeConversationId, { messages, expiresAt: Date.now() + historyTtl })
          loadedConversationIdRef.current = activeConversationId
          setThread({ id: activeConversationId, messages })
          setHistoryFailure(null)
        } else if (!abortController.signal.aborted) {
          setHistoryFailure(activeConversationId)
        }
      } catch (e: unknown) {
        const err = e as { name?: string }
        if (!abortController.signal.aborted && err?.name !== 'AbortError') {
          setHistoryFailure(activeConversationId)
        }
      }
    }

    fetchConversation()

    return () => {
      abortController.abort()
    }
  }, [activeConversationId, API_URL, documentId, historyAttempt])

  // ---------------------------------------------------------------------------
  // Fallback: fetch persisted messages after stream ends with no content.
  // This is a safety net only — the normal path is streaming content directly.
  // ---------------------------------------------------------------------------
  const fetchConversationFallback = useCallback(
    async (conversationId: string, requestId: string, signal: AbortSignal) => {
      try {
        const res = await fetch(`${API_URL}/api/v1/conversations/${conversationId}`, {
          signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
          headers: { Authorization: `Bearer ${accessTokenRef.current}` },
          cache: 'no-store',
        })
        if (res.ok) {
          const data = await res.json()
          if (signal.aborted) return false
          const msgs: Message[] = data.messages || []
          const index = msgs.findIndex(message => message.id === requestId && message.role === 'user')
          if (index >= 0 && msgs[index + 1]?.role === 'assistant' && msgs[index + 1]?.content.trim()) {
            setThread(prev => {
              if (prev?.id !== conversationId) return prev
              // Safety guard: only replace if we don't already have an assistant response with content
              const last = prev.messages.at(-1)
              if (last?.role === 'assistant' && last.content.trim().length > 0) {
                return prev
              }
              return { id: conversationId, messages: msgs }
            })
            return true
          }
        }
      } catch {
        return false
      }
      return false
    },
    [API_URL]
  )

  // ---------------------------------------------------------------------------
  // Send message + stream response
  // ---------------------------------------------------------------------------
  const handleSubmit = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault()
      if (!composerReady || !input.trim() || isStreamingRef.current || (retry && retry.until > Date.now())) return

      let currentConvoId = activeConversationId
      isStreamingRef.current = true
      setIsStreaming(true)
      setComposerError('')
      setProgress('Connecting')
      const controller = new AbortController()
      streamAbort.current = controller
      streamConversation.current = currentConvoId

      // ----- Create conversation if first message in a new chat -----
      if (!currentConvoId) {
        try {
          const res = await fetch(`${API_URL}/api/v1/conversations`, {
            method: 'POST',
            signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)]),
            headers: {
              'Content-Type': 'application/json',
              Authorization: `Bearer ${accessTokenRef.current}`,
            },
            body: JSON.stringify({
              title: input.trim().substring(0, 40) + (input.length > 40 ? '...' : ''),
              document_id: documentId,
            }),
          })
          if (res.ok) {
            const data = await res.json()
            if (controller.signal.aborted) throw new Error('Request cancelled')
            if (typeof data.id !== 'string' || !data.id) throw new Error('Conversation unavailable')
            currentConvoId = data.id
            streamConversation.current = data.id
            // Mark this conversation as already loaded locally so the subsequent activeConversationId
            // update does not trigger a stale fetchConversation() request.
            loadedConversationIdRef.current = data.id
            onConversationCreated(data.id)
          } else {
            throw new Error('Conversation unavailable')
          }
        } catch {
          setComposerError(controller.signal.aborted ? 'Request cancelled.' : 'Could not start the conversation. Your question is saved here. Try sending it again.')
          isStreamingRef.current = false
          setIsStreaming(false)
          streamAbort.current = null
          return
        }
      } else {
        loadedConversationIdRef.current = currentConvoId
      }

      if (!currentConvoId) return
      const streamConversationId = currentConvoId
      const userMessage = input.trim()
      const requestId = crypto.randomUUID()
      history.current.delete(streamConversationId)
      setInput('')

      // Optimistic UI: add user message + empty assistant placeholder
      setThread(prev => ({
        id: streamConversationId,
        messages: [
          ...(prev?.id === streamConversationId ? prev.messages : []),
          { id: requestId, role: 'user', content: userMessage },
          { role: 'assistant', content: '' },
        ],
      }))

      setProgress('Connecting')
      const waiting = setTimeout(() => setProgress(current =>
        current === 'Connecting' ? 'Waiting for the backend to respond' : current), 1800)
      const t_send = performance.now()
      let firstChunkLogged = false
      let assistantContent = ''
      let rejection: string | undefined
      let delay = 0

      try {
        const response = await fetch(
          `${API_URL}/api/v1/conversations/${currentConvoId}/messages`,
          {
            method: 'POST',
            signal: AbortSignal.any([controller.signal, AbortSignal.timeout(100_000)]),
            headers: {
              'Content-Type': 'application/json',
              Authorization: `Bearer ${accessTokenRef.current}`,
            },
            body: JSON.stringify({
              query: userMessage,
              request_id: requestId,
              document_id: documentId,
              answer_depth: answerDepth,
            }),
          }
        )

        if (!response.ok) {
          rejection = {
            401: 'Your session expired. Sign in again to continue.',
            403: 'Chat is unavailable. Check Privacy settings.',
            404: 'This conversation or document is unavailable. Open the document from your library.',
            429: 'The application’s chat request or active stream limit was reached.',
            503: 'Document chat is temporarily unavailable. Try again shortly.',
          }[response.status as 401 | 403 | 404 | 429 | 503] ?? 'Chat could not start. Please try again.'
          delay = retrySeconds(Number(response.headers.get('Retry-After')))
          throw new Error(`Backend returned ${response.status}`)
        }

        const reader = response.body?.getReader()
        const decoder = new TextDecoder()

        if (!reader) {
          throw new Error('Response body is not readable')
        }

        // Maintain persistent buffer across all reader.read() calls.
        let buffer = ''
        let readerDone = false

        while (!readerDone) {
          const { value, done } = await reader.read()
          readerDone = done

          // Decode even on the final chunk (done=true, value may have data)
          if (value) {
            buffer += decoder.decode(value, { stream: !done })
          }

          // Final flush when the reader is done
          if (done) {
            const tail = decoder.decode()
            if (tail) buffer += tail
          }

          // Process all complete SSE frames in the buffer right now
          const { events, remaining } = extractSseEvents(buffer)
          buffer = remaining

          let text = ''
          let citations: Message['citations']
          for (const event of events) {
            if (event.kind === 'chunk') {
              if (!firstChunkLogged) {
                console.log(`[PERF_CHAT] first_chunk_to_ui_ms=${Math.round(performance.now() - t_send)}`)
                firstChunkLogged = true
              }
              text += event.content
            } else if (event.kind === 'progress') {
              setProgress(progressLabels[event.stage])
            } else if (event.kind === 'citations') {
              citations = event.citations
            } else if (event.kind === 'error') {
              rejection = event.message
              delay = event.retryAfter
              break
            } else if (event.kind === 'done') {
              console.log(`[PERF_CHAT] stream_completed_ms=${Math.round(performance.now() - t_send)}`)
            }
          }
          assistantContent += text
          if (rejection) {
            await reader.cancel().catch(() => {})
            throw new Error('Chat rejected')
          }
          if (text || citations) {
            setThread(prev => {
              if (prev?.id !== streamConversationId) return prev
              const next = [...prev.messages]
              const last = next[next.length - 1]
              if (last?.role === 'assistant') {
                next[next.length - 1] = { ...last, content: last.content + text, citations: citations ?? last.citations }
              } else {
                next.push({ role: 'assistant', content: text, citations })
              }
              return { id: streamConversationId, messages: next }
            })
          }
        }

        // The server persists a verified answer before it sends text.
        if (!assistantContent) throw new Error('No answer arrived')

      } catch (e) {
        if (!controller.signal.aborted && !rejection) console.error('[CHAT] stream interrupted', e instanceof Error ? e.name : 'error')

        if (!rejection && !controller.signal.aborted && !assistantContent
            && await fetchConversationFallback(streamConversationId, requestId, controller.signal)) return
        if (assistantContent || (controller.signal.aborted && selectedConversation.current !== streamConversationId)) return
        setThread(prev => {
          if (prev?.id !== streamConversationId || prev.messages.at(-2)?.id !== requestId) return prev
          return { id: streamConversationId, messages: prev.messages.slice(0, -2) }
        })
        const message = rejection ?? (controller.signal.aborted ? 'Response cancelled.'
          : e instanceof DOMException && e.name === 'TimeoutError' ? 'Chat timed out.' : 'Chat was interrupted.')
        if (delay) setRetry({ until: Date.now() + delay * 1000, seconds: delay })
        setComposerError(message)
        setInput(current => current || userMessage)

      } finally {
        clearTimeout(waiting)
        streamAbort.current = null
        isStreamingRef.current = false
        setIsStreaming(false)
      }
    },
    [composerReady, retry,
      API_URL,
      answerDepth,
      activeConversationId,
      documentId,
      input,
      onConversationCreated,
      fetchConversationFallback,
    ]
  )

  // ---------------------------------------------------------------------------
  // Render (Aligned with design-system/pages/chat.md and MASTER.md)
  // ---------------------------------------------------------------------------
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-[#0A0A0A] font-sans border-l border-[#262626]">
      {/* Header */}
      <div className="shrink-0 border-b border-[#262626] px-4 py-3 bg-[#0A0A0A] flex items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="w-7 h-7 rounded-md bg-[#171717] border border-[#262626] flex items-center justify-center shrink-0">
            <Sparkles className="w-3.5 h-3.5 text-[#FFFFFF]" />
          </div>
          <div>
            <h3 className="font-semibold text-xs tracking-tight text-[#FFFFFF]">DocuMind AI</h3>
            <p className="text-[11px] text-[#737373]">Ask questions about this document</p>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-[11px] font-mono text-[#737373]">Depth:</span>
          <select
            aria-label="Answer depth"
            value={answerDepth}
            onChange={e => setAnswerDepth(e.target.value as 'low' | 'medium' | 'high')}
            className="text-xs font-mono bg-[#111111] border border-[#262626] rounded-md px-2 py-1 text-[#E5E5E5] focus:outline-none focus:border-[#404040]"
          >
            <option value="low">Low (Concise)</option>
            <option value="medium">Medium (Balanced)</option>
            <option value="high">High (Detailed)</option>
          </select>
        </div>
      </div>

      {/* Messages */}
      <div
        ref={chatContainerRef}
        onScroll={handleScroll}
        className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain px-4 py-6 sm:px-6 space-y-6"
      >
        {historyLoading ? (
          <p role="status" className="text-xs text-[#A3A3A3]">Loading conversation…</p>
        ) : messages.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center px-4">
            <div className="w-9 h-9 rounded-lg bg-[#111111] border border-[#262626] flex items-center justify-center mb-3">
              <Bot className="w-4 h-4 text-[#A3A3A3]" />
            </div>
            <h4 className="text-xs font-medium text-[#FFFFFF] mb-1">Document Assistant Ready</h4>
            <p className="text-xs text-[#737373] max-w-[260px] leading-relaxed">
              Ask anything about this document. Citations are verified against source pages.
            </p>
          </div>
        ) : (
          messages.map((msg, i) => (
            <div key={i} className={`flex w-full ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
              {msg.role === 'user' ? (
                /* User Message: Right-aligned text block, subtle 8px radius, elevated surface per chat.md */
                <div className="max-w-[85%] rounded-[8px] bg-[#111111] border border-[#262626] px-3.5 py-2.5 text-xs text-[#FFFFFF] leading-relaxed whitespace-pre-wrap break-words">
                  {msg.content}
                </div>
              ) : (
                /* AI Response: Left-aligned, transparent background, structured research text */
                <div className="w-full bg-transparent px-0.5 py-1 text-xs leading-relaxed text-[#E5E5E5]">
                  {msg.content.includes('[System Error:') ? (
                    <div className="rounded-[8px] bg-red-950/20 border border-red-800/40 p-3 text-xs text-red-400 font-mono flex items-start gap-2.5">
                      <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                      <div className="flex-1 whitespace-pre-wrap break-words">{msg.content.replace(/^[\n\s]+/, '')}</div>
                    </div>
                  ) : msg.content === '' && isStreaming && i === messages.length - 1 ? (
                    <div role="status" className="h-5 text-[#A3A3A3]">{progress}</div>
                  ) : (
                    <div className="prose prose-invert prose-xs max-w-none break-words text-[#E5E5E5] [&_h1]:text-sm [&_h1]:font-semibold [&_h1]:text-white [&_h2]:text-xs [&_h2]:font-semibold [&_h2]:text-white [&_h3]:text-xs [&_h3]:font-medium [&_h3]:text-[#A3A3A3] [&_p]:leading-relaxed [&_code]:font-mono [&_code]:text-[11px] [&_pre]:bg-[#111111] [&_pre]:border [&_pre]:border-[#262626] [&_pre]:rounded-md [&>p:first-child]:mt-0 [&>p:last-child]:mb-0">
                      <Suspense fallback={<p className="whitespace-pre-wrap">{msg.content}</p>}>
                        <AssistantMarkdown content={msg.content} />
                      </Suspense>
                    </div>
                  )}

                  {/* Citations / Source Cards */}
                  {msg.citations && msg.citations.length > 0 && (
                    <div className="mt-3 pt-3 border-t border-[#262626] flex flex-wrap gap-1.5">
                      {msg.citations.map((citation, index) => {
                        const page = physicalPage(citation.page_number)
                        const destination = citationPage(citation, documentId, pageCount)
                        const filename = citation.filename || 'Document'
                        const style = 'inline-flex items-center gap-1.5 rounded-md border border-[#262626] bg-[#111111] px-2 py-1 font-mono text-[11px] text-[#A3A3A3]'
                        const title = `Relevance Score: ${citation.relevance_score.toFixed(2)}`
                        const label = (
                          <>
                            <span className="font-medium text-white">[{index + 1}]</span>
                            <span className="max-w-[140px] truncate">{filename}</span>
                            {page !== null && <span className="text-[#737373]">p.{page}</span>}
                          </>
                        )
                        return destination === null ? (
                          <span key={index} className={style} title={title}>{label}</span>
                        ) : (
                          <button
                            key={index}
                            type="button"
                            className={`${style} cursor-pointer hover:bg-[#171717] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white`}
                            title={title}
                            aria-label={`Go to page ${destination} in ${filename}`}
                            onClick={() => onCitationSelected(citation)}
                          >
                            {label}
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))
        )}
        <div ref={messagesEndRef} className="h-2" />
      </div>

      {/* Composer (Input Area) */}
      <div className="shrink-0 p-3.5 bg-[#0A0A0A] border-t border-[#262626]">
        {historyFailure && historyFailure === activeConversationId && (
          <p role="alert" className="mb-2 text-xs text-white">
            Conversation history could not load.{' '}
            <button type="button" className="underline" onClick={() => {
              setHistoryFailure(null)
              setHistoryAttempt(value => value + 1)
            }}>Retry</button>
          </p>
        )}
        {composerError && <p role="alert" className="mb-2 text-xs text-white">
          {composerError}
          {retry && ` Try again in about ${retry.seconds <= 60
            ? `${retry.seconds} seconds` : `${Math.ceil(retry.seconds / 60)} minutes`}.`}
        </p>}
        <form
          onSubmit={handleSubmit}
          className="relative flex items-end gap-2 bg-[#111111] border border-[#262626] rounded-lg p-2 focus-within:border-[#404040] transition-colors"
        >
          <textarea
            maxLength={4000}
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                handleSubmit(e)
              }
            }}
            disabled={!documentReady || isStreaming}
            placeholder={!documentReady ? 'Chat is available once the document is ready.' : isStreaming ? progress : 'Ask a question about this document...'}
            className="min-w-0 flex-1 min-h-[38px] max-h-[140px] resize-none bg-transparent px-2 py-1 text-xs text-[#FFFFFF] placeholder:text-[#737373] focus:outline-none disabled:opacity-50"
            rows={1}
          />
          {isStreaming && <button type="button" onClick={() => streamAbort.current?.abort()} className="px-2 text-xs underline">Cancel</button>}
          <button
            type="submit"
            disabled={!composerReady || isStreaming || retry !== null || !input.trim()}
            className="shrink-0 flex items-center justify-center w-7 h-7 rounded-md bg-[#FFFFFF] text-[#000000] hover:bg-[#E5E5E5] transition-colors disabled:opacity-30 disabled:hover:bg-[#FFFFFF]"
            title="Send question"
          >
            <Send className="w-3.5 h-3.5" />
          </button>
        </form>
        <div className="text-center mt-2">
          <p className="text-[10px] text-[#737373] font-mono">Answers grounded strictly in document context.</p>
        </div>
      </div>
    </div>
  )
}
