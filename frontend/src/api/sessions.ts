import { request, requestJson } from './client'

export interface Session {
  id: string
  title: string | null
  updated_at: string
}

export interface Citation {
  number: number
  chunk_id: string
  source_id: string
  filename: string
  page: number | null
  text: string
}

export interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
}

type AnswerEvent =
  | { type: 'delta'; text: string }
  | { type: 'done'; message: Message }
  | { type: 'error'; message: string }

let loading: Promise<Session[]> | null = null

/** The user's sessions, latest first. Creates one if there are none, so there is always somewhere to go. */
export function loadSessions(): Promise<Session[]> {
  // Shared while running: two calls at once would each create a first session.
  loading ??= requestJson<Session[]>('/sessions')
    .then(async (found) => (found.length > 0 ? found : [await createSession()]))
    .finally(() => {
      loading = null
    })
  return loading
}

export const createSession = () => requestJson<Session>('/sessions', { method: 'POST' })
export const listMessages = (sessionId: string) =>
  requestJson<Message[]>(`/sessions/${sessionId}/messages`)

/** Asks a question. Calls onText for each piece of the answer; resolves with the saved message. */
export async function ask(
  sessionId: string,
  content: string,
  onText: (text: string) => void,
  signal: AbortSignal,
): Promise<Message> {
  const res = await request(`/sessions/${sessionId}/messages`, {
    method: 'POST',
    body: { content },
    signal,
  })
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) throw new Error('The answer was cut off. Try again.')
    buffer += value
    const events = buffer.split('\n\n')
    buffer = events.pop()! // the last piece may be incomplete
    for (const raw of events) {
      const event: AnswerEvent = JSON.parse(raw.slice('data: '.length))
      if (event.type === 'delta') onText(event.text)
      else if (event.type === 'error') throw new Error(event.message)
      else return event.message
    }
  }
}
