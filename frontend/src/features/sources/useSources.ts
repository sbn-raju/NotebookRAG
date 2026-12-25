import { useEffect, useState } from 'react'
import { listSources, uploadSource, type Source } from '@/api/sources'

const POLL_MS = 1500

/** A file this tab is sending, until the server lists it as a source. */
export interface Upload {
  id: string
  name: string
  size: number
  percent: number
  error?: string
  sourceId?: string // set once the server has accepted it
}

export function useSources(sessionId: string, onUploaded: () => void) {
  const [sources, setSources] = useState<Source[]>([])
  const [uploads, setUploads] = useState<Upload[]>([])
  const [loaded, setLoaded] = useState(false)
  const [offline, setOffline] = useState(false)

  const listed = new Set(sources.map((s) => s.source_id))
  const pending = uploads.filter((u) => !u.sourceId || !listed.has(u.sourceId))
  const waiting =
    !loaded ||
    offline ||
    pending.some((u) => u.sourceId) ||
    sources.some((s) => s.status === 'uploaded' || s.status === 'processing')

  // Poll only while something can still change.
  useEffect(() => {
    if (!waiting) return
    let stopped = false
    let timer: number | undefined
    async function poll() {
      try {
        const next = await listSources(sessionId)
        if (stopped) return
        setSources(next)
        setLoaded(true)
        setOffline(false)
      } catch {
        if (stopped) return
        setOffline(true)
      }
      timer = window.setTimeout(poll, POLL_MS)
    }
    void poll()
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [waiting, sessionId])

  function update(id: string, changes: Partial<Upload>) {
    setUploads((all) => all.map((u) => (u.id === id ? { ...u, ...changes } : u)))
  }

  async function upload(file: File) {
    const id = crypto.randomUUID()
    setUploads((all) => [{ id, name: file.name, size: file.size, percent: 0 }, ...all])
    try {
      const sourceId = await uploadSource(sessionId, file, (percent) => update(id, { percent }))
      update(id, { sourceId, percent: 100 })
      onUploaded()
    } catch (e) {
      update(id, { error: e instanceof Error ? e.message : 'Upload failed' })
    }
  }

  return {
    sources,
    loaded,
    uploads: pending,
    offline,
    addFiles: (files: File[]) => files.forEach((file) => void upload(file)),
    dismiss: (id: string) => setUploads((all) => all.filter((u) => u.id !== id)),
  }
}
