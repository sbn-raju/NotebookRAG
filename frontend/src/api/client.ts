const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'

export interface User {
  id: string
  email: string
  name: string
}

export interface AuthResponse {
  access_token: string
  user: User
}

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

// Kept in memory only, so injected scripts can't find it in browser storage.
// After a reload, the httpOnly refresh cookie provides a new one.
let accessToken: string | null = null
let refreshing: Promise<AuthResponse> | null = null
let onSignedOut = () => {}

export function setAccessToken(token: string | null) {
  accessToken = token
}

export function setSignedOutHandler(handler: () => void) {
  onSignedOut = handler
}

interface Options {
  method?: string
  body?: unknown
  signal?: AbortSignal
}

async function send(path: string, { method = 'GET', body, signal }: Options): Promise<Response> {
  const headers: Record<string, string> = {}
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let res: Response
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'include',
      signal,
    })
  } catch (e) {
    if (signal?.aborted) throw e
    throw new ApiError(0, 'Can’t reach the server. Check your connection and try again.')
  }
  if (res.ok) return res
  const detail = (await res.json().catch(() => null))?.detail
  throw new ApiError(
    res.status,
    typeof detail === 'string' ? detail : `The server returned an error (${res.status})`,
  )
}

/** Gets a new access token from the refresh cookie. Rejects with status 401 if signed out. */
export function refreshSession(): Promise<AuthResponse> {
  // Each cookie works once, so only one refresh may run at a time, across all tabs.
  refreshing ??= navigator.locks
    .request('notebookrag-refresh', async () => {
      const res = await send('/auth/refresh', { method: 'POST' })
      const auth: AuthResponse = await res.json()
      accessToken = auth.access_token
      return auth
    })
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

/** Calls the API as the signed-in user, renewing an expired access token once. */
export async function request(path: string, options: Options = {}): Promise<Response> {
  try {
    return await send(path, options)
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 401) throw e
  }
  try {
    await refreshSession()
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) onSignedOut()
    throw e
  }
  return send(path, options)
}

export async function requestJson<T>(path: string, options?: Options): Promise<T> {
  return (await request(path, options)).json()
}

/** For sign-in and sign-up, where 401 means wrong details rather than an expired token. */
export async function authenticate(path: string, body: unknown): Promise<AuthResponse> {
  const auth: AuthResponse = await (await send(path, { method: 'POST', body })).json()
  accessToken = auth.access_token
  return auth
}

export function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : 'Something went wrong'
}
