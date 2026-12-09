// Retry only safe reads. Never replay an upload, delete, consent change or chat POST.
const transientStatuses = new Set([408, 500, 502, 503, 504])
// The live free-tier backend took longer than the previous ~62-second budget.
const delays = [500, 1500, 10_000, 25_000, 40_000, 50_000]
const recoveryBudgetMs = 150_000
const requestTimeoutMs = 30_000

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
  const deadline = AbortSignal.timeout(recoveryBudgetMs)
  const recovery = init.signal ? AbortSignal.any([init.signal, deadline]) : deadline
  for (let attempt = 0; ; attempt++) {
    recovery.throwIfAborted()
    const signal = AbortSignal.any([recovery, AbortSignal.timeout(requestTimeoutMs)])
    try {
      const response = await fetch(url, { ...init, signal, cache: 'no-store' })
      if (!transientStatuses.has(response.status) || attempt >= delays.length) return response
      // Release the failed response before retrying.
      if (response.body) void response.body.cancel().catch(() => {})
    } catch (error) {
      if (recovery.aborted || attempt >= delays.length) throw error
    }
    await pause(delays[attempt], recovery)
  }
}
