import { toUiError } from '@vet/ui'

/**
 * Saves the file a GET of this site answers, under the name the server gives it. Rejects with a UiError: a link with
 * `download` tells the reader nothing when the server refuses.
 */
export async function saveFile(url: string): Promise<void> {
  const response = await fetch(url, { credentials: 'same-origin' }).catch(() => null)
  const name = /filename="?([^";]+)/.exec(response?.headers.get('Content-Disposition') ?? '')?.[1]
  const file = response?.ok && name ? await response.blob().catch(() => null) : null
  if (!file) throw toUiError({ ...(await response?.json().catch(() => null)), httpStatus: response?.status })
  const address = URL.createObjectURL(file)
  Object.assign(document.createElement('a'), { href: address, download: name }).click()
  URL.revokeObjectURL(address)
}
