'use client'

import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import { createClient } from '@/utils/supabase/client'
import { readLibraryPage, type LibraryPage } from '@/utils/supabase/document-library'
import { Upload, FileText, Trash2, ArrowRight, Loader2, AlertCircle } from 'lucide-react'
import { InferenceAuthorization } from './InferenceAuthorization'
import { WorkspaceLink } from './WorkspaceLink'

const activeStatuses = new Set(['queued', 'processing', 'retrying'])
const documentDateFormat = new Intl.DateTimeFormat('en-US', {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
})
const statusLabels: Record<string, string> = {
  pending: 'Awaiting upload',
  queued: 'Queued for a worker',
  retrying: 'Retry scheduled',
}

const uploadMimeTypes: Record<string, string> = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
}

function putFile(url: string, file: File, mimeType: string, progress: (value: number) => void) {
  return new Promise<void>((resolve, reject) => {
    const upload = new XMLHttpRequest()
    upload.open('PUT', url)
    upload.timeout = 90_000
    upload.setRequestHeader('Content-Type', mimeType)
    upload.upload.onprogress = event => {
      if (event.lengthComputable) progress(Math.round(event.loaded * 100 / event.total))
    }
    upload.onload = () => {
      if (upload.status >= 200 && upload.status < 300) resolve()
      else reject(new Error('Could not upload this document. Try again.'))
    }
    upload.onerror = upload.ontimeout = () => reject(new Error('Upload connection interrupted. Try again.'))
    upload.send(file)
  })
}

export function DocumentDashboard({ ownerId, initialPage }: { ownerId: string; initialPage: LibraryPage | null }) {
  const [library, setLibrary] = useState(initialPage)
  const [page, setPage] = useState(0)
  const [libraryError, setLibraryError] = useState(initialPage === null ? 'Could not load your documents.' : null)
  const [ingestionAccepting, setIngestionAccepting] = useState<boolean | null>(null)
  const [checkingIngestion, setCheckingIngestion] = useState(false)
  const ingestionCheck = useRef(false)
  const [isUploading, setIsUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<number | null>(null)
  const uploadInProgress = useRef(false)
  const [error, setError] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [actingOn, setActingOn] = useState<{ id: string; action: 'retry' | 'cancel' | 'delete' } | null>(null)
  const documentAction = useRef(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const request = useRef<AbortController | null>(null)
  const currentOwner = useRef(true)
  const documents = library?.documents ?? []
  const firstReadyId = documents.find(document => document.status === 'ready')?.id
  const supabase = useMemo(() => createClient(), [])
  const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

  useEffect(() => {
    const { data: { subscription } } = supabase.auth.onAuthStateChange((_event, session) => {
      if (session?.user.id !== ownerId) {
        currentOwner.current = false
        request.current?.abort()
        setLibrary(null)
        setIngestionAccepting(null)
        setError(null)
        setLibraryError('Sign in again to view your documents.')
      }
    })
    return () => {
      subscription.unsubscribe()
      request.current?.abort()
    }
  }, [ownerId, supabase])

  const fetchDocuments = useCallback(async (isPolling = false, signal?: AbortSignal, targetPage = page) => {
    if (!currentOwner.current || signal?.aborted || (isPolling && request.current)) return false
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    if (!isPolling) setIsLoading(true)
    try {
      const abortSignal = signal ? AbortSignal.any([controller.signal, signal]) : controller.signal
      const result = await readLibraryPage(supabase, ownerId, targetPage, abortSignal)
      if (abortSignal.aborted || !currentOwner.current) return false
      setLibrary(result)
      setPage(targetPage)
      setLibraryError(null)
      return true
    } catch {
      if (!controller.signal.aborted && !signal?.aborted && currentOwner.current) {
        setLibraryError('Could not refresh your documents. Try again.')
      }
      return false
    } finally {
      if (request.current === controller) {
        request.current = null
        if (!isPolling) setIsLoading(false)
      }
    }
  }, [ownerId, page, supabase])

  const checkIngestion = async () => {
    if (ingestionCheck.current) return
    ingestionCheck.current = true
    setCheckingIngestion(true)
    setError(null)
    try {
      const { data: { session } } = await supabase.auth.getSession()
      if (session?.user.id !== ownerId) throw new Error('Sign in to check upload availability.')
      const response = await fetch(`${API_URL}/api/v1/documents/?limit=1`, {
        headers: { Authorization: `Bearer ${session.access_token}` },
        signal: AbortSignal.timeout(12_000),
      })
      if (!response.ok) throw new Error('Upload availability could not be checked.')
      const status = await response.json()
      if (currentOwner.current) setIngestionAccepting(status.ingestion_accepting === true)
    } catch {
      if (currentOwner.current) {
        setIngestionAccepting(null)
        setError('Could not check upload availability. If the service is starting, try again shortly.')
      }
    } finally {
      ingestionCheck.current = false
      setCheckingIngestion(false)
    }
  }

  const hasActiveJob = documents.some(doc => activeStatuses.has(doc.status))
  useEffect(() => {
    if (!hasActiveJob) return
    const controller = new AbortController()
    let delay = 4000
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      if (document.visibilityState === 'visible') {
        const ok = await fetchDocuments(true, controller.signal)
        delay = ok ? 4000 : Math.min(delay * 2, 30000)
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, delay)
    }
    timer = setTimeout(poll, delay)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [hasActiveJob, fetchDocuments])

  const handleProcessingAction = async (id: string, action: 'retry' | 'cancel') => {
    if (documentAction.current) return
    documentAction.current = true
    setActingOn({ id, action })
    setError(null)
    try {
      const { data: { session } } = await supabase.auth.getSession()
      if (session?.user.id !== ownerId) throw new Error('Sign in to manage processing.')
      const res = await fetch(`${API_URL}/api/v1/documents/${id}/${action}`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${session.access_token}` },
        signal: AbortSignal.timeout(25_000),
      })
      if (!res.ok) {
        await fetchDocuments(true)
        if (action === 'retry' && res.status === 503) {
          const data = await res.json()
          throw new Error(data.detail || 'Could not retry this document.')
        }
        throw new Error(action === 'retry' ? 'Could not retry this document.' : 'Could not cancel processing.')
      }
      await fetchDocuments()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not update processing.')
    } finally {
      documentAction.current = false
      setActingOn(null)
    }
  }

  const handleUpload = async (file?: File) => {
    if (!file || ingestionAccepting !== true || uploadInProgress.current) return
    const extension = file.name.split('.').at(-1)?.toLowerCase() ?? ''
    const mimeType = uploadMimeTypes[extension]
    if (!mimeType || (file.type && file.type !== mimeType) || file.size === 0 || file.size > 15 * 1024 ** 2) {
      if (fileInputRef.current) fileInputRef.current.value = ''
      setError('Choose a non-empty PDF, DOCX, PNG or JPEG file up to 15 MB.')
      return
    }

    uploadInProgress.current = true
    setUploadProgress(null)
    setIsUploading(true)
    setError(null)
    
    try {
      const { data: { session } } = await supabase.auth.getSession()
      if (session?.user.id !== ownerId) throw new Error('Not authenticated')

      // 1. Get signed URL
      const signedUrlRes = await fetch(`${API_URL}/api/v1/documents/signed-url`, {
        method: 'POST',
        signal: AbortSignal.timeout(25_000),
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${session.access_token}`
        },
        body: JSON.stringify({
          filename: file.name,
          file_type: mimeType,
          file_size_bytes: file.size
        })
      })

      if (!signedUrlRes.ok) {
        if (signedUrlRes.status === 503) setIngestionAccepting(false)
        const errData = await signedUrlRes.json()
        throw new Error(errData.detail || 'Failed to get upload URL')
      }

      const { document_id, signed_url, file_path } = await signedUrlRes.json()

      // 2. Upload directly to Supabase Storage
      await putFile(signed_url, file, mimeType, setUploadProgress)

      // 3. Register document
      const registerRes = await fetch(`${API_URL}/api/v1/documents/register`, {
        method: 'POST',
        signal: AbortSignal.timeout(25_000),
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${session.access_token}`
        },
        body: JSON.stringify({
          document_id,
          file_path,
          original_filename: file.name,
          file_type: mimeType,
          file_size_bytes: file.size
        })
      })

      if (!registerRes.ok) {
        if (registerRes.status === 503) setIngestionAccepting(false)
        const errData = await registerRes.json()
        throw new Error(errData.detail || 'Failed to register document')
      }

      await fetchDocuments()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      uploadInProgress.current = false
      setIsUploading(false)
      setUploadProgress(null)
      if (fileInputRef.current) {
        fileInputRef.current.value = ''
      }
    }
  }
  
  const handleDelete = async (id: string) => {
    if (documentAction.current || !confirm('Are you sure you want to delete this document?')) return
    documentAction.current = true
    setActingOn({ id, action: 'delete' })
    setError(null)
    
    try {
      const { data: { session } } = await supabase.auth.getSession()
      if (session?.user.id !== ownerId) throw new Error('Not authenticated')

      const res = await fetch(`${API_URL}/api/v1/documents/${id}`, {
        method: 'DELETE',
        signal: AbortSignal.timeout(25_000),
        headers: {
          'Authorization': `Bearer ${session.access_token}`
        }
      })
      
      if (!res.ok) throw new Error('Failed to delete document')
      
      await fetchDocuments()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      documentAction.current = false
      setActingOn(null)
    }
  }

  const formatBytes = (bytes: number, decimals = 2) => {
      if (!+bytes) return '0 Bytes'
      const k = 1024
      const dm = decimals < 0 ? 0 : decimals
      const sizes = ['Bytes', 'KB', 'MB', 'GB']
      const i = Math.floor(Math.log(bytes) / Math.log(k))
      return `${parseFloat((bytes / Math.pow(k, i)).toFixed(dm))} ${sizes[i]}`
  }

  return (
    <div className="space-y-6">
      <div
        className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center"
        onDragOver={event => event.preventDefault()}
        onDrop={event => {
          event.preventDefault()
          if (event.dataTransfer.files.length !== 1) {
            setError('Drop one document at a time.')
            return
          }
          void handleUpload(event.dataTransfer.files[0])
        }}
      >
        <div>
          <h2 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">Your Documents</h2>
          <p className="text-sm text-zinc-500 dark:text-zinc-400 mt-1">
            {ingestionAccepting === true
              ? 'Manage your indexed documents and uploads.'
              : ingestionAccepting === false
                ? 'Uploads need an approved account and an online processing worker. You can still open ready documents.'
                : 'Check upload availability to see if your account can upload now.'}
          </p>
        </div>
        
        <div>
          {ingestionAccepting !== true && (
            <button type="button" className="mr-3 text-sm underline disabled:opacity-50" disabled={checkingIngestion}
              onClick={() => void checkIngestion()}>
              {checkingIngestion ? 'Checking uploads…' : 'Check upload availability'}
            </button>
          )}
          <input
            type="file"
            ref={fileInputRef}
            onChange={event => void handleUpload(event.target.files?.[0])}
            disabled={isUploading || ingestionAccepting !== true}
            className="hidden"
            accept=".pdf,.docx,.png,.jpg,.jpeg"
          />
          {ingestionAccepting === true && <button
            onClick={() => fileInputRef.current?.click()}
            disabled={isUploading}
            className="inline-flex items-center justify-center gap-2 rounded-full text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950 disabled:pointer-events-none disabled:opacity-50 bg-zinc-900 text-zinc-50 hover:bg-zinc-800 h-10 px-6 py-2 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200 shadow-sm"
          >
            {isUploading ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                {uploadProgress === null ? "Preparing upload..." : uploadProgress < 100 ? `Uploading ${uploadProgress}%` : "Registering document..."}
              </>
            ) : (
              <>
                <Upload className="w-4 h-4" />
                Upload Document
              </>
            )}
          </button>}
        </div>
      </div>

      <InferenceAuthorization />

      {(libraryError || error) && (
        <div className="p-4 rounded-xl bg-red-50 text-red-900 border border-red-200 dark:bg-red-950/50 dark:text-red-200 dark:border-red-900/50 text-sm flex items-start gap-3">
          <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
          <div role="alert"><span>{libraryError ?? error}</span><button className="ml-3 underline disabled:opacity-50" type="button" disabled={isLoading} onClick={() => void fetchDocuments()}>{isLoading ? 'Refreshing…' : 'Refresh'}</button></div>
        </div>
      )}

      {isLoading && !library ? (
        <div className="flex flex-col items-center justify-center p-12 text-zinc-500">
          <Loader2 className="w-8 h-8 animate-spin text-zinc-400 mb-4" />
          <p className="text-sm font-medium">Loading your documents…</p>
        </div>
      ) : !library ? null : documents.length === 0 && !libraryError && page === 0 ? (
        <div className="flex flex-col items-center justify-center p-12 py-20 border-2 border-dashed rounded-2xl border-zinc-200 dark:border-zinc-800 bg-white/50 dark:bg-zinc-950/50 text-center">
          <div className="w-16 h-16 rounded-2xl bg-zinc-100 dark:bg-zinc-900 flex items-center justify-center mb-6">
            <FileText className="w-8 h-8 text-zinc-400" />
          </div>
          <h3 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100 mb-2">No documents yet</h3>
          {ingestionAccepting === true && (
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={isUploading}
              className="inline-flex items-center justify-center gap-2 rounded-full text-sm font-medium transition-colors bg-white border border-zinc-200 text-zinc-900 hover:bg-zinc-50 h-10 px-6 py-2 dark:bg-zinc-900 dark:border-zinc-800 dark:text-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50"
            >
              <Upload className="w-4 h-4" />
              Upload your first document
            </button>
          )}
        </div>
      ) : (
        <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 overflow-hidden shadow-sm">
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left whitespace-nowrap">
              <thead className="text-xs text-zinc-500 uppercase bg-zinc-50 dark:bg-zinc-900/50 border-b border-zinc-200 dark:border-zinc-800">
                <tr>
                  <th className="px-6 py-4 font-semibold tracking-wider">Name</th>
                  <th className="px-6 py-4 font-semibold tracking-wider">Status</th>
                  <th className="px-6 py-4 font-semibold tracking-wider">Size</th>
                  <th className="px-6 py-4 font-semibold tracking-wider">Date</th>
                  <th className="px-6 py-4 font-semibold tracking-wider text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                {documents.map(doc => (
                  <tr key={doc.id} className="hover:bg-zinc-50/80 dark:hover:bg-zinc-900/30 transition-colors">
                    <td className="px-6 py-4">
                      <div className="flex items-center gap-3">
                        <div className="w-8 h-8 rounded bg-zinc-100 dark:bg-zinc-900 flex items-center justify-center shrink-0">
                          <FileText className="w-4 h-4 text-zinc-500" />
                        </div>
                        <span className="font-medium text-zinc-900 dark:text-zinc-100 truncate max-w-[200px] sm:max-w-xs md:max-w-md">
                          {doc.original_filename}
                        </span>
                      </div>
                    </td>
                    <td className="px-6 py-4">
                      <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold tracking-wide uppercase border ${
                        doc.status === 'ready' 
                          ? 'bg-green-50 text-green-700 border-green-200/60 dark:bg-green-500/10 dark:text-green-400 dark:border-green-500/20'
                          : doc.status === 'failed'
                          ? 'bg-red-50 text-red-700 border-red-200/60 dark:bg-red-500/10 dark:text-red-400 dark:border-red-500/20'
                          : activeStatuses.has(doc.status)
                          ? 'bg-yellow-50 text-yellow-700 border-yellow-200/60 dark:bg-yellow-500/10 dark:text-yellow-400 dark:border-yellow-500/20'
                          : 'bg-zinc-100 text-zinc-800 border-zinc-200 dark:bg-zinc-800 dark:text-zinc-300 dark:border-zinc-700'
                      }`}>
                        {activeStatuses.has(doc.status) && (
                          <Loader2 className="w-3 h-3 animate-spin" />
                        )}
                        {statusLabels[doc.status] ?? doc.status}
                      </span>
                    </td>
                    <td className="px-6 py-4 text-zinc-500 dark:text-zinc-400 font-medium">
                      {formatBytes(doc.file_size_bytes)}
                    </td>
                    <td className="px-6 py-4 text-zinc-500 dark:text-zinc-400">
                      <time dateTime={doc.created_at}>{documentDateFormat.format(new Date(doc.created_at))}</time>
                    </td>
                    <td className="px-6 py-4 text-right">
                      <div className="flex items-center justify-end gap-2">
                        {doc.status === 'ready' ? (
                          <WorkspaceLink
                            href={`/dashboard/documents/${doc.id}`}
                            aria-label="Ask AI"
                            prefetchMode={doc.id === firstReadyId ? 'eager' : 'intent'}
                            feedback="Opening workspace…"
                            className="relative inline-flex items-center gap-1.5 bg-zinc-900 text-zinc-50 hover:bg-zinc-800 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200 font-medium text-xs rounded-full px-4 py-2 transition-colors shadow-sm active:opacity-70"
                          >
                            Ask AI <ArrowRight className="w-3 h-3" />
                          </WorkspaceLink>
                        ) : ingestionAccepting === true && (doc.status === 'failed' || doc.status === 'cancelled') ? (
                          <button
                            type="button"
                            disabled={actingOn !== null}
                            onClick={() => handleProcessingAction(doc.id, 'retry')}
                            className="rounded-full border px-3 py-2 text-xs font-medium disabled:opacity-50"
                          >
                            {actingOn?.id === doc.id && actingOn.action === 'retry' ? 'Retrying…' : 'Retry'}
                          </button>
                        ) : activeStatuses.has(doc.status) ? (
                          <button
                            type="button"
                            disabled={actingOn !== null}
                            onClick={() => handleProcessingAction(doc.id, 'cancel')}
                            className="rounded-full px-3 py-2 text-xs font-medium text-zinc-500 disabled:opacity-50"
                          >
                            {actingOn?.id === doc.id && actingOn.action === 'cancel' ? 'Cancelling…' : 'Cancel processing'}
                          </button>
                        ) : null}

                        <button 
                          type="button"
                          disabled={actingOn !== null}
                          onClick={() => handleDelete(doc.id)}
                          className="p-2 text-zinc-400 hover:text-red-600 hover:bg-red-50 dark:hover:text-red-400 dark:hover:bg-red-950/30 rounded-full transition-colors ml-2"
                          title="Delete document"
                        >
                          {actingOn?.id === doc.id && actingOn.action === 'delete' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Trash2 className="w-4 h-4" />}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {library && (page > 0 || library.hasMore) && (
        <nav aria-label="Document pages" className="flex items-center gap-4 text-sm">
          <button type="button" className="underline disabled:opacity-50" disabled={page === 0 || isLoading}
            onClick={() => void fetchDocuments(false, undefined, page - 1)}>Previous</button>
          <span>Page {page + 1}</span>
          <button type="button" className="underline disabled:opacity-50" disabled={!library.hasMore || isLoading}
            onClick={() => void fetchDocuments(false, undefined, page + 1)}>Next</button>
        </nav>
      )}
    </div>
  )
}
