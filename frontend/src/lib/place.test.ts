import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { deviceOf, inBrowser, isInside, placeLine, readPlace, type Device, type Place } from './place'

const FENCE = { lat: 1, lng: 100, radius_m: 200 }
type Spot = { latitude: number; accuracy: number }
const NEAR: Spot = { latitude: 1.0003, accuracy: 40 }
const FAR: Spot = { latitude: 1.01, accuracy: 40 }

/** A device whose quick measure and GPS the test answers by hand, and what the browser says about the permission. */
function device(permission?: PermissionState, userAgent = 'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/142.0.0.0 Mobile Safari/537.36') {
  const found = ({ latitude, accuracy }: Spot) => ({ coords: { latitude, longitude: 100, accuracy } })
  const failure = (code: number) => ({ code, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2 })
  type Ask = [(position: unknown) => void, (failure: unknown) => void, PositionOptions]
  const quick: Ask[] = []
  const gps: Ask[] = []
  const clearWatch = vi.fn()
  vi.stubGlobal('navigator', {
    userAgent,
    geolocation: { getCurrentPosition: (...ask: Ask) => void quick.push(ask), watchPosition: (...ask: Ask) => gps.push(ask), clearWatch },
    permissions: permission ? { query: () => Promise.resolve({ state: permission }) } : undefined,
  })
  const answers = (asked: Ask[]) => ({ says: (spot: Spot) => asked[0]?.[0](found(spot)), fails: (code = 3) => asked[0]?.[1](failure(code)) })
  return { quick: answers(quick), gps: answers(gps), options: () => [quick[0]?.[2], gps[0]?.[2]], clearWatch }
}

/** Whether the read has ended, and with what; `heard` is what it said on the way. */
function start(signal?: AbortSignal) {
  const read: { place?: Place; heard: Place[]; ended?: true } = { heard: [] }
  void readPlace(FENCE, { signal, onProgress: (place) => read.heard.push(place) }).then((place) => Object.assign(read, { place, ended: true }))
  return read
}
const after = (ms: number) => vi.advanceTimersByTimeAsync(ms)

describe('reading the position', () => {
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('asks for the quick measure and GPS at once, and ends on a sure quick one', async () => {
    const { quick, options, clearWatch } = device()
    const read = start()
    expect(options()).toEqual([
      { enableHighAccuracy: false, timeout: 4_000, maximumAge: 30_000 },
      { enableHighAccuracy: true, timeout: 15_000, maximumAge: 0 },
    ])
    quick.says(NEAR)
    await after(0)
    expect(read.place).toMatchObject({ state: 'ready', distance_m: 33, accuracy_m: 40 })
    expect(clearWatch).toHaveBeenCalledWith(1) // GPS stops with the read
  })

  it.each([
    ['inside', { latitude: 1.0004, accuracy: 10 }],
    ['outside by more than its error', { latitude: 1.01, accuracy: 10 }],
  ])('ends on the first GPS measure that is sure it is %s', async (_where, spot) => {
    const { gps } = device()
    const read = start()
    gps.says(spot)
    await after(0)
    expect(read.place).toMatchObject({ state: 'ready', lat: spot.latitude })
  })

  it('does not believe a quick measure outside while GPS may still say the person has arrived', async () => {
    const { quick, gps } = device()
    const read = start()
    quick.says(FAR)
    await after(3_000)
    expect(read.place).toBeUndefined()
    gps.says(NEAR)
    await after(0)
    expect(read.place).toMatchObject({ state: 'ready', lat: 1.0003 })
  })

  it('gives a rough GPS measure five seconds to improve, saying how far it is, then takes the best', async () => {
    const { gps } = device()
    const read = start()
    gps.says({ latitude: 1.002, accuracy: 900 })
    gps.says({ latitude: 1.0025, accuracy: 300 })
    gps.says({ latitude: 1.003, accuracy: 600 })
    expect(read.heard.at(-1)).toEqual({ state: 'reading', accuracy_m: 300 })
    await after(4_900)
    expect(read.place).toBeUndefined()
    await after(200)
    expect(read.place).toMatchObject({ state: 'ready', lat: 1.0025, accuracy_m: 300 })
  })

  it('never lets a rough quick measure stand in for a GPS that failed', async () => {
    const { quick, gps } = device()
    const read = start()
    quick.says({ latitude: 1.0003, accuracy: 900 })
    gps.fails()
    await after(0)
    expect(read.place).toEqual({ state: 'failed' })
  })

  it('says how far away the device is when only the quick measure knows', async () => {
    const { quick, gps } = device()
    const read = start()
    gps.fails()
    await after(0)
    expect(read.place).toBeUndefined()
    quick.says(FAR)
    await after(0)
    expect(read.place).toMatchObject({ state: 'ready', lat: 1.01 })
  })

  it.each([
    ['prompt', 'question'],
    ['denied', 'page'],
    ['granted', 'device'],
    [undefined, 'unknown'],
  ] as const)('says at once what blocks the position when the permission is %s', async (permission, by) => {
    const { quick } = device(permission)
    const read = start()
    quick.fails(1)
    await after(0)
    expect(read.place).toEqual({ state: 'blocked', by })
  })

  it('prefers any GPS measure to a quick one outside, which may date from before the person arrived', async () => {
    const { quick, gps } = device()
    const read = start()
    quick.says(FAR)
    gps.says({ latitude: 1.0003, accuracy: 250 })
    await after(5_000)
    expect(read.place).toMatchObject({ state: 'ready', distance_m: 33 })
  })

  it('waits for a GPS that lost the position for a moment', async () => {
    const { quick, gps } = device()
    const read = start()
    quick.fails()
    gps.fails(2)
    await after(4_000)
    expect(read.place).toBeUndefined()
    gps.says(NEAR)
    await after(0)
    expect(read.place).toMatchObject({ state: 'ready' })
  })

  it('does not take time limits that ran out behind the open question for a GPS that failed', async () => {
    const { quick, gps } = device('prompt')
    const read = start()
    await after(0)
    quick.fails()
    gps.fails()
    await after(0)
    expect(read.place).toBeUndefined()
    gps.says(NEAR)
    await after(0)
    expect(read.place).toMatchObject({ lat: 1.0003 })
  })

  it('takes them for a failed GPS on an iPhone, which counts only from the answer on', async () => {
    const { quick, gps } = device('prompt', 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 Version/18.5 Mobile/15E148 Safari/604.1')
    const read = start()
    await after(0)
    quick.fails()
    gps.fails()
    await after(0)
    expect(read.place).toEqual({ state: 'failed' })
  })

  it('names the blocked page when a refusal reached only the permission', async () => {
    device('denied')
    const read = start()
    await after(20_000)
    expect(read.place).toEqual({ state: 'blocked', by: 'page' })
  })

  it('gives a GPS that came back its whole time to improve', async () => {
    const { quick, gps } = device()
    const read = start()
    quick.fails()
    gps.fails(2)
    await after(4_500)
    gps.says({ latitude: 1.002, accuracy: 900 })
    await after(4_000)
    expect(read.place).toBeUndefined()
    gps.says(NEAR)
    await after(0)
    expect(read.place).toMatchObject({ lat: 1.0003 })
  })

  it('gives up on a GPS that stays lost', async () => {
    const { quick, gps } = device()
    const read = start()
    quick.fails()
    gps.fails(2)
    await after(5_000)
    expect(read.place).toEqual({ state: 'failed' })
  })

  it('stops GPS and its timers at once when it is told to, and says nothing more', async () => {
    const { gps, clearWatch } = device('granted')
    const stop = new AbortController()
    const read = start(stop.signal)
    stop.abort()
    await after(0)
    expect(clearWatch).toHaveBeenCalledWith(1)
    expect(vi.getTimerCount()).toBe(0)
    gps.says(NEAR)
    await after(0)
    expect(read).toEqual({ heard: [], place: undefined, ended: true })
  })

  it('ends even when the browser never says whether it is allowed', async () => {
    const { quick } = device()
    Object.assign(navigator, { permissions: { query: () => new Promise(() => {}) } })
    const read = start()
    quick.fails(1)
    await after(20_000)
    expect(read.place).toEqual({ state: 'blocked', by: 'unknown' })
  })

  it('says that the browser is asking, then that the question is open, and still takes a late answer', async () => {
    const { gps } = device('prompt')
    const read = start()
    await after(0)
    expect(read.heard).toEqual([{ state: 'reading', asking: true }])
    await after(20_000)
    expect(read.heard.at(-1)).toEqual({ state: 'blocked', by: 'question' })
    expect(read.ended).toBeUndefined()
    gps.says(NEAR)
    await after(0)
    expect(read.place).toMatchObject({ state: 'ready' })
  })

  it('ends when the device never answers', async () => {
    device('granted')
    const read = start()
    await after(20_000)
    expect(read.place).toEqual({ state: 'failed' })
  })

  it('says so when the browser has no positions', async () => {
    vi.stubGlobal('navigator', {})
    expect(await readPlace(FENCE)).toEqual({ state: 'unavailable' })
  })
})

describe('the line about the position', () => {
  const ready = (distance_m: number, accuracy_m: number): Place => ({ state: 'ready', lat: 1, lng: 100, distance_m, accuracy_m, read_at: 0 })
  const words = (place: Place, device: Device = 'android') => {
    const { title, detail = '', steps = [] } = placeLine(place, FENCE, device)
    return [title, detail, ...steps].join(' ')
  }

  it('says the distance inside and outside', () => {
    expect(words(ready(33, 20))).toBe('Trong phạm vi văn phòng Cách nơi chấm công khoảng 33 m')
    expect(words(ready(1100, 20))).toContain('Bạn đang ở ngoài phạm vi 200 m của nơi chấm công Cách khoảng 1,1 km.')
    expect([isInside(ready(200, 20), FENCE), isInside(ready(201, 20), FENCE), isInside(ready(9_000, 20), undefined), isInside({ state: 'failed' }, undefined)]).toEqual([true, false, true, false])
  })

  it('does not say outside when the error reaches the office', () => {
    expect(words(ready(900, 1500))).toContain('Vị trí chưa đủ chính xác Máy báo sai số khoảng 1,5 km')
    expect(words(ready(9000, 1500))).toContain('ngoài phạm vi')
  })

  it('sends a person at an office computer to the phone', () => {
    for (const place of [ready(5882, 50), ready(900, 1500), { state: 'failed' } as const]) expect(words(place, 'computer')).toContain('Hãy mở trang này trên điện thoại để chấm công')
  })

  it('gives the steps of the device in hand, and the browser first inside Lark', () => {
    expect(words({ state: 'blocked', by: 'question' }, 'ios')).toContain('Bấm Hỏi lại quyền vị trí')
    expect(words({ state: 'blocked', by: 'page' })).toContain('cạnh địa chỉ trang')
    expect(words({ state: 'blocked', by: 'device' }, 'ios')).toContain('Dịch vụ định vị')
    expect(words({ state: 'blocked', by: 'page' }, 'computer')).toContain('Hoặc mở trang này trên điện thoại')
    for (const by of ['question', 'page', 'device', 'unknown'] as const) expect(placeLine({ state: 'blocked', by }, FENCE, 'lark').steps?.[0]).toContain('Mở bằng trình duyệt')
  })

  it.each([
    ['Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Lark/7.40.0', 'lark'],
    ['Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 Version/26.0 Mobile/15E148 Safari/604.1', 'ios'],
    ['Mozilla/5.0 (Linux; Android 16; K) AppleWebKit/537.36 Chrome/140.0.0.0 Mobile Safari/537.36', 'android'],
    ['Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36', 'computer'],
    ['Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36 Lark/7.40.0', 'computer'],
  ])('knows the device of %s', (agent, device) => {
    expect(deviceOf(agent)).toBe(device)
  })

  it('knows an iPad that calls itself a Mac', () => {
    const agent = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/26.0 Safari/605.1.15'
    expect([deviceOf(agent, 5), deviceOf(agent, 0)]).toEqual(['ios', 'computer'])
  })

  it('marks the same page for the browser, whatever its address holds', () => {
    expect(inBrowser('https://erp.example/workspace/hr/my/home?a=1')).toBe('https://erp.example/workspace/hr/my/home?a=1&lk_mobile_jump_to_browser=true&lk_jump_to_browser=true')
  })
})
