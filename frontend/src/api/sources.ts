import { requestJson } from './client'

export interface Source {
  source_id: string
  filename: string
  size_bytes: number
  status: 'uploaded' | 'processing' | 'ready' | 'failed'
  error: string | null
  chunk_count: number | null
  stage: string | null
  percent: number | null
}

interface UploadTarget {
  source_id: string
  s3_key: string
  upload_url: string
  headers: Record<string, string>
  expires_in: number
}

// XMLHttpRequest because fetch does not report upload progress.
function putToS3(target: UploadTarget, file: File, onProgress: (percent: number) => void) {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', target.upload_url)
    for (const [name, value] of Object.entries(target.headers)) xhr.setRequestHeader(name, value)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`S3 rejected the upload (${xhr.status})`))
    // The browser hides the reason: usually the bucket's CORS rule or the network.
    xhr.onerror = () => reject(new Error('Could not reach S3. Check the network and the bucket CORS rule.'))
    xhr.send(file)
  })
}

export const listSources = (sessionId: string) =>
  requestJson<Source[]>(`/sessions/${sessionId}/sources`)

/** Uploads a file directly from the browser to S3, then asks the API to verify and queue it. */
export async function uploadSource(
  sessionId: string,
  file: File,
  onProgress: (percent: number) => void,
): Promise<string> {
  const sources = `/sessions/${sessionId}/sources`
  const target = await requestJson<UploadTarget>(`${sources}/upload-url`, {
    method: 'POST',
    body: { filename: file.name, size_bytes: file.size },
  })
  await putToS3(target, file, onProgress)
  await requestJson(`${sources}/${target.source_id}/complete`, { method: 'POST' })
  return target.source_id
}
