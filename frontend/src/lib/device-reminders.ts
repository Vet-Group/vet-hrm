import { useEffect, useState } from 'react'

/** Whether this browser shows the reminders of the Workspace. `denied`: the person, or the browser, blocked them;
 *  `unsupported`: no Web Push here (an iPhone before the app is on its home screen). */
export type DeviceReminders = 'checking' | 'on' | 'off' | 'denied' | 'unsupported'

/** The shell turns notifications on and off (its sheet, `?push_setup=1`) and says so with this event. */
const PUSH_CHANGED = 'vet:push-changed'
/** The service worker of the Workspace, which holds the subscription. */
const SCOPE = '/workspace/'

async function look(): Promise<DeviceReminders> {
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) return 'unsupported'
  if (Notification.permission === 'denied') return 'denied'
  try {
    const worker = await navigator.serviceWorker.getRegistration(SCOPE)
    return Notification.permission === 'granted' && (await worker?.pushManager.getSubscription()) ? 'on' : 'off'
  } catch {
    return 'off' // the sheet of the shell says what is wrong
  }
}

/** The state of this browser, read again when the shell changes it and when the page is shown again. */
export function useDeviceReminders(): DeviceReminders {
  const [state, setState] = useState<DeviceReminders>('checking')
  useEffect(() => {
    let left = false
    const read = () => void look().then((found) => !left && setState(found))
    read()
    window.addEventListener(PUSH_CHANGED, read)
    document.addEventListener('visibilitychange', read)
    return () => {
      left = true
      window.removeEventListener(PUSH_CHANGED, read)
      document.removeEventListener('visibilitychange', read)
    }
  }, [])
  return state
}
