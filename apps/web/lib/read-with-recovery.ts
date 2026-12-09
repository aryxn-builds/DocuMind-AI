// Retry only safe reads. Never replay an upload, delete, consent change or chat POST.
const transientStatuses = new Set([408, 500, 502, 503, 504])
const delays = [500, 1500]

function pause(ms: number, signal?: AbortSignal | null) {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) { reject(signal.reason); return }
    const finish = () => { signal?.removeEventListener('abort', abort); resolve() }
    const timer = setTimeout(finish, ms)
    function abort() {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
      reject(signal?.reason)
    }
    signal?.addEventListener('abort', abort, { once: true })
  })
}

export async function readWithRecovery(url: string, init: RequestInit = {}): Promise<Response> {
  if ((init.method ?? 'GET').toUpperCase() !== 'GET') throw new Error('Only GET requests may be retried')
  const parent = init.signal
  for (let attempt = 0; ; attempt++) {
    parent?.throwIfAborted()
    const timeout = AbortSignal.timeout(20_000)
    const signal = parent ? AbortSignal.any([parent, timeout]) : timeout
    try {
      const response = await fetch(url, { ...init, signal, cache: 'no-store' })
      if (!transientStatuses.has(response.status) || attempt >= delays.length) return response
      // Release the failed response before retrying.
      if (response.body) void response.body.cancel().catch(() => {})
    } catch (error) {
      if (parent?.aborted || attempt >= delays.length) throw error
    }
    await pause(delays[attempt], parent)
  }
}
