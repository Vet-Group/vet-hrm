import { toUiError } from '@vet/ui'

/**
 * Saves the file a GET of this site answers, under the name the server gives it. Rejects with a UiError: a link with
 * `download` tells the reader nothing when the server refuses. With a `body` the request is a POST, which keeps what
 * it names out of the URL.
 */
export async function saveFile(url: string, body?: URLSearchParams): Promise<void> {
  const post = body ? { method: 'POST', body, headers: { 'X-Frappe-CSRF-Token': window.csrf_token ?? '' } } : {}
  const response = await fetch(url, { credentials: 'same-origin', ...post }).catch(() => null)
  const name = /filename="?([^";]+)/.exec(response?.headers.get('Content-Disposition') ?? '')?.[1]
  const file = response?.ok && name ? await response.blob().catch(() => null) : null
  if (!file) throw toUiError({ ...(await response?.json().catch(() => null)), httpStatus: response?.status })
  const address = URL.createObjectURL(file)
  Object.assign(document.createElement('a'), { href: address, download: name }).click()
  URL.revokeObjectURL(address)
}
