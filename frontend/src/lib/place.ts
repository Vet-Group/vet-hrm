import { formatNumber } from '@vet/ui'
import { distanceMeters } from './checkin'

export interface Fence {
  lat: number
  lng: number
  radius_m: number
}

/** `read_at`: `performance.now()` of the measure. `accuracy_m`: how far off the device says it may be. */
interface Measured {
  state: 'ready'
  lat: number
  lng: number
  distance_m: number
  accuracy_m: number
  read_at: number
}

/** Where the device is, as the card knows it: being read (`asking`: the browser waits for the person's answer), read, or why it is not. */
export type Place =
  | { state: 'reading'; accuracy_m?: number; asking?: boolean }
  | Measured
  // `question`: nobody said yes yet, so asking again helps; `page`: this site is blocked and the browser will not ask
  // again; `device`: the site is allowed, so the phone or the computer blocks the browser itself.
  | { state: 'blocked'; by: 'question' | 'page' | 'device' | 'unknown' }
  | { state: 'unavailable' }
  | { state: 'failed' }

/** The browser's standing answer about the position; undefined where it cannot say. */
export async function positionPermission(): Promise<PermissionStatus | undefined> {
  try {
    return await navigator.permissions.query({ name: 'geolocation' })
  } catch {
    return undefined
  }
}

const BLOCKED_BY = { prompt: 'question', denied: 'page', granted: 'device' } as const

/** A quick measure may be one the device already made this recently. */
const CACHED_MS = 30_000
/** How long GPS may improve on a first answer that cannot tell inside from outside, or come back after losing the position. */
const PATIENCE_MS = 5_000
/** Some in-app browsers never answer at all. */
const SILENT_MS = 20_000

/**
 * Reads the position once. A quick measure (Wi-Fi and cell towers) and GPS run side by side, and the first one that is
 * sure ends the read: inside the radius with an error no larger than it, or, for GPS only, outside by more than its
 * error. A quick one may date from before the person arrived, so outside it counts only when GPS gave nothing, and a
 * rough one never does. `onProgress` hears what is known meanwhile. The read ends with nothing once `signal` stops it;
 * while the browser's question is open it goes on, since the answer may still come.
 */
export function readPlace(
  fence: Fence | undefined,
  { signal, onProgress = () => {} }: { signal?: AbortSignal; onProgress?: (place: Place) => void } = {},
): Promise<Place | undefined> {
  const geolocation = typeof navigator === 'undefined' ? undefined : navigator.geolocation
  if (!geolocation) return Promise.resolve({ state: 'unavailable' })
  if (signal?.aborted) return Promise.resolve(undefined)
  return new Promise((resolve) => {
    let ended = false
    let quickDone = false
    let gpsDone = false
    let denied = false
    let quickAway: Measured | undefined
    let best: Measured | undefined
    let permission: PermissionStatus | undefined
    let watch: number | undefined = undefined
    const timers: Partial<Record<'silent' | 'patience' | 'lost', ReturnType<typeof setTimeout>>> = {}

    const stop = () => {
      Object.values(timers).forEach(clearTimeout)
      if (watch !== undefined) geolocation.clearWatch(watch)
    }
    const end = (place: Place | undefined) => {
      if (ended) return
      ended = true
      signal?.removeEventListener('abort', onAbort)
      stop()
      resolve(place)
    }
    const onAbort = () => end(undefined)
    signal?.addEventListener('abort', onAbort)

    const known = (): Place => best ?? quickAway ?? { state: 'failed' }
    const endWhenBothDone = () => {
      // Chrome counts its time limits while its question is still open: running out of time then says nothing about the GPS.
      // Not so on an iPhone: Safari counts from the answer on, and may call the permission `prompt` after an Allow.
      const unanswered = !best && !quickAway && permission?.state === 'prompt' && /Chrome\//.test(navigator.userAgent)
      if (quickDone && gpsDone && !unanswered) end(known())
    }
    const keep = ({ coords }: GeolocationPosition): Measured => {
      const here = { lat: coords.latitude, lng: coords.longitude }
      return { state: 'ready', ...here, distance_m: fence ? distanceMeters(here, fence) : 0, accuracy_m: Math.round(coords.accuracy), read_at: performance.now() }
    }
    const exact = (place: Measured) => fence !== undefined && place.accuracy_m <= fence.radius_m
    const refused = (failure: GeolocationPositionError): boolean => {
      if (failure.code !== failure.PERMISSION_DENIED) return false
      denied = true
      void positionPermission().then((now) => end({ state: 'blocked', by: now ? BLOCKED_BY[now.state] : 'unknown' }))
      return true
    }
    const onSilence = () => {
      if (denied) return end({ state: 'blocked', by: 'unknown' }) // the browser never said what blocks it
      if (permission?.state === 'denied') return end({ state: 'blocked', by: BLOCKED_BY.denied })
      if (best || permission?.state !== 'prompt') return end(known())
      onProgress({ state: 'blocked', by: 'question' })
      timers.silent = setTimeout(onSilence, SILENT_MS)
    }

    timers.silent = setTimeout(onSilence, SILENT_MS)
    void positionPermission().then((found) => {
      permission = found
      if (found?.state === 'prompt' && !ended && !best) onProgress({ state: 'reading', asking: true })
    })

    geolocation.getCurrentPosition(
      (found) => {
        quickDone = true
        const place = keep(found)
        if (exact(place)) {
          if (isInside(place, fence)) return end(place)
          quickAway = place
        }
        endWhenBothDone()
      },
      (failure) => {
        quickDone = true
        if (!refused(failure)) endWhenBothDone()
      },
      { enableHighAccuracy: false, timeout: 4_000, maximumAge: CACHED_MS },
    )
    if (ended) return
    watch = geolocation.watchPosition(
      (found) => {
        if (ended) return
        const place = keep(found)
        if (exact(place) && (isInside(place, fence) || place.distance_m - place.accuracy_m > (fence?.radius_m ?? 0))) return end(place)
        if (!best || place.accuracy_m < best.accuracy_m) best = place
        clearTimeout(timers.lost)
        timers.lost = undefined
        onProgress({ state: 'reading', accuracy_m: best.accuracy_m })
        timers.patience ??= setTimeout(() => end(known()), PATIENCE_MS)
      },
      (failure) => {
        if (refused(failure)) return
        const giveUp = () => {
          gpsDone = true
          endWhenBothDone()
        }
        if (failure.code === failure.POSITION_UNAVAILABLE) timers.lost ??= setTimeout(giveUp, PATIENCE_MS)
        else giveUp()
      },
      { enableHighAccuracy: true, timeout: 15_000, maximumAge: 0 },
    )
    if (ended) stop() // it answered before it had given its number
  })
}

/** The device may punch by its position. An office without a position asks for none. */
export const isInside = (place: Place, fence: Fence | undefined): boolean => place.state === 'ready' && (!fence || place.distance_m <= fence.radius_m)

/** The distance says outside, but the error is so large that the office may lie within it. */
const isRough = (place: Measured, fence: Fence): boolean => place.accuracy_m > fence.radius_m && place.distance_m - place.accuracy_m <= fence.radius_m

/** Metres up to a kilometre, then kilometres. */
const lengthText = (metres: number): string => (metres < 1_000 ? `${formatNumber(metres)} m` : `${formatNumber(Math.round(metres / 100) / 10)} km`)

export type Device = 'lark' | 'ios' | 'android' | 'computer'

/** What the person holds, from the user agent (Lark on a computer is a computer: it has no GPS either): it only picks the words of the help. */
export function deviceOf(userAgent: string, touchPoints = 0): Device {
  // Safari on an iPad calls itself a Macintosh, and no Mac has a touch screen.
  const phone = /iPhone|iPad|iPod/.test(userAgent) || (userAgent.includes('Macintosh') && touchPoints > 1) ? 'ios' : userAgent.includes('Android') ? 'android' : 'computer'
  return phone !== 'computer' && /\b(Lark|Feishu)\b/i.test(userAgent) ? 'lark' : phone
}

/**
 * Safari, and every browser and app page on an iPhone, keeps a refusal until the page is loaded again: asking once more
 * without that fails at once and shows no question (`Geolocation::startRequest` of WebKit). Chrome's engine says 537.
 */
export const asksOncePerLoad = (userAgent: string): boolean => /AppleWebKit\/6/.test(userAgent)

/** The same page in the phone's or the computer's own browser: the two parameters are the documented ones of Lark. */
export function inBrowser(href: string): string {
  const url = new URL(href)
  url.searchParams.set('lk_mobile_jump_to_browser', 'true')
  url.searchParams.set('lk_jump_to_browser', 'true')
  return url.href
}

export interface PlaceLine {
  /** In a few words, what is known; it is also why the punch button is disabled when it is. */
  title: string
  detail?: string
  /** What the person can do about it, in order. */
  steps?: string[]
}

const ALLOW_DEVICE: Record<Device, string> = {
  lark: 'Cho Lark dùng vị trí: mở Cài đặt của điện thoại, chọn Lark, Vị trí, Khi dùng ứng dụng, rồi mở lại trang này.',
  ios: 'Mở Cài đặt của điện thoại, Quyền riêng tư & Bảo mật, Dịch vụ định vị. Bật lên, chọn trình duyệt đang dùng, Khi dùng ứng dụng, bật Vị trí chính xác.',
  android: 'Vuốt từ trên màn hình xuống và bật Vị trí. Rồi vào Cài đặt, Ứng dụng, chọn trình duyệt đang dùng, Quyền, Vị trí, cho phép khi dùng.',
  computer: 'Vào phần Quyền riêng tư trong cài đặt của máy tính, bật Vị trí cho trình duyệt.',
}
const ALLOW_PAGE = 'Bấm biểu tượng cạnh địa chỉ trang trên thanh địa chỉ, tìm mục Vị trí và chọn Cho phép.'
const OPEN_BROWSER = 'Bấm Mở bằng trình duyệt, đăng nhập nếu được hỏi, rồi chọn Cho phép khi trình duyệt hỏi vị trí.'
const NO_GPS = 'Máy tính không có GPS nên hay đoán sai vị trí. Hãy mở trang này trên điện thoại để chấm công.'

const BLOCKED_TITLE = {
  question: 'Chưa có quyền đọc vị trí',
  page: 'Trang này đang bị chặn vị trí',
  device: 'Máy đang tắt vị trí cho trình duyệt',
  unknown: 'Chưa có quyền đọc vị trí',
} as const

function blockedSteps(by: 'question' | 'page' | 'device' | 'unknown', device: Device): string[] {
  if (device === 'lark') return [OPEN_BROWSER, `Hoặc làm cách này. ${ALLOW_DEVICE.lark}`]
  if (by === 'question') return ['Bấm Hỏi lại quyền vị trí, rồi chọn Cho phép.', `Không thấy câu hỏi hiện ra? ${ALLOW_DEVICE[device]}`]
  if (device === 'computer') return [by === 'device' ? ALLOW_DEVICE.computer : ALLOW_PAGE, 'Hoặc mở trang này trên điện thoại để chấm công.']
  // A phone whose location is off as a whole may also report the site as blocked.
  if (by === 'page') return [ALLOW_PAGE, `Vẫn bị chặn? ${ALLOW_DEVICE[device]}`, 'Quay lại đây và bấm Đọc lại vị trí.']
  if (by === 'device') return [ALLOW_DEVICE[device], 'Quay lại đây và bấm Đọc lại vị trí.']
  return [ALLOW_PAGE, ALLOW_DEVICE[device], 'Quay lại đây và bấm Đọc lại vị trí.']
}

/** The line of the card about where the device is, with what to do when it cannot be used. */
export function placeLine(place: Place, fence: Fence | undefined, device: Device): PlaceLine {
  if (place.state === 'reading') {
    if (place.asking) return { title: 'Đang chờ quyền vị trí', detail: 'Trình duyệt đang hỏi: hãy chọn Cho phép.' }
    return {
      title: 'Đang đọc vị trí…',
      detail: place.accuracy_m === undefined ? 'Thường mất vài giây.' : `Sai số còn khoảng ${lengthText(place.accuracy_m)}, đang đọc kỹ hơn.`,
    }
  }
  if (place.state === 'blocked') return { title: BLOCKED_TITLE[place.by], steps: blockedSteps(place.by, device) }
  if (place.state === 'unavailable') {
    return { title: 'Trình duyệt này không đọc được vị trí', steps: [device === 'lark' ? OPEN_BROWSER : 'Mở trang này bằng Chrome hoặc Safari trên điện thoại.'] }
  }
  if (place.state === 'failed') {
    if (device === 'computer') return { title: 'Chưa đọc được vị trí', steps: [NO_GPS] }
    return {
      title: 'Chưa đọc được vị trí',
      steps: [
        'Bật cả Vị trí và Wi-Fi của điện thoại. Không cần nối Wi-Fi nào: chỉ cần bật là đọc trong nhà nhanh hơn.',
        'Lại gần cửa sổ hoặc chỗ thoáng, rồi bấm Đọc lại vị trí.',
        ...(device === 'lark' ? [`Vẫn không được: ${OPEN_BROWSER}`] : []),
      ],
    }
  }
  if (!fence || isInside(place, fence)) return { title: 'Trong phạm vi văn phòng', detail: fence ? `Cách nơi chấm công khoảng ${lengthText(place.distance_m)}` : undefined }
  if (isRough(place, fence)) {
    return {
      title: 'Vị trí chưa đủ chính xác',
      detail: `Máy báo sai số khoảng ${lengthText(place.accuracy_m)}, nên chưa biết bạn có ở văn phòng không.`,
      steps: device === 'computer' ? [NO_GPS] : [ALLOW_DEVICE[device], 'Bật Wi-Fi của điện thoại, lại gần cửa sổ, rồi bấm Đọc lại vị trí.'],
    }
  }
  return {
    title: `Bạn đang ở ngoài phạm vi ${formatNumber(fence.radius_m)} m của nơi chấm công`,
    detail: `Cách khoảng ${lengthText(place.distance_m)}.`,
    steps: [device === 'computer' ? NO_GPS : 'Đang ở văn phòng mà vẫn báo sai: bật Wi-Fi của điện thoại, lại gần cửa sổ, rồi bấm Đọc lại vị trí.'],
  }
}
