import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { GestureFilter, TAP_WAIT_MS, toGesture, type Gesture } from '../src/input'

describe('toGesture', () => {
  it('reads a tap with no eventType (CLICK = 0, left out) inside an envelope', () => {
    expect(toGesture({ listEvent: { containerID: 3, currentSelectItemName: 'Today' } })).toEqual(
      { kind: 'tap', index: 0, name: 'Today', from: 'list' })
    expect(toGesture({ listEvent: { currentSelectItemIndex: 3, currentSelectItemName: 'X' } })?.index).toBe(3)
    expect(toGesture({ textEvent: { containerID: 2 } })).toEqual({ kind: 'tap', from: 'text' })
    expect(toGesture({ sysEvent: { eventSource: 2 } })).toEqual({ kind: 'tap', from: 'sys', source: 2 })
  })

  it('reads the other gestures and the OS events', () => {
    expect(toGesture({ sysEvent: { eventType: 3 } })?.kind).toBe('double')
    expect(toGesture({ textEvent: { eventType: 1 } })?.kind).toBe('up')
    expect(toGesture({ textEvent: { eventType: 2 } })?.kind).toBe('down')
    expect(toGesture({ sysEvent: { eventType: 9, eventSource: 2 } })).toEqual({ kind: 'hold', from: 'sys', source: 2 })
    expect(toGesture({ sysEvent: { eventType: 10 } })?.kind).toBe('release')
    expect(toGesture({ sysEvent: { eventType: 4 } })?.kind).toBe('covered')
    expect(toGesture({ sysEvent: { eventType: 5 } })?.kind).toBe('uncovered')
    expect(toGesture({ sysEvent: { eventType: 7 } })?.kind).toBe('exit')
    expect(toGesture({ sysEvent: { eventType: 6 } })?.kind).toBe('exit')
    expect(toGesture({ textEvent: { eventType: 'SCROLL_BOTTOM_EVENT' } })?.kind).toBe('down')
    expect(toGesture({ menuItemClickEvent: { itemID: 2 } })).toEqual({ kind: 'menu', item: 2, from: 'menu' })
  })

  it('ignores what is not for it', () => {
    expect(toGesture({})).toBeNull()
    expect(toGesture({ sysEvent: { eventType: 8, imuData: { x: 1 } } })).toBeNull() // IMU
    expect(toGesture({ audioEvent: { audioPcm: [] } })).toBeNull()
    expect(toGesture({ textEvent: { eventType: 99 } })).toBeNull()
    expect(toGesture({ textEvent: { eventType: 'NOPE' } })).toBeNull()
  })
})

describe('GestureFilter', () => {
  let got: Gesture[]
  let f: GestureFilter
  beforeEach(() => {
    vi.useFakeTimers()
    got = []
    f = new GestureFilter((g) => got.push(g))
  })
  afterEach(() => vi.useRealTimers())

  const listTap = (index: number): Gesture => ({ kind: 'tap', index, name: `item ${index}`, from: 'list' })
  const sysTap: Gesture = { kind: 'tap', from: 'sys', source: 2 }

  it('one touch reported by the list and then by the system is one tap, with its line', () => {
    f.push(listTap(2), true)
    vi.advanceTimersByTime(80)
    f.push(sysTap, true)
    vi.advanceTimersByTime(500)
    expect(got).toEqual([listTap(2)])
  })

  it('the system report first: the tap waits for the list report, and takes its line', () => {
    f.push(sysTap, true)
    vi.advanceTimersByTime(60)
    f.push(listTap(1), true)
    vi.advanceTimersByTime(500)
    expect(got).toEqual([listTap(1)])
  })

  it('a list tap no report names a line comes after a wait, without one', () => {
    f.push(sysTap, true)
    vi.advanceTimersByTime(TAP_WAIT_MS - 1)
    expect(got).toEqual([])
    vi.advanceTimersByTime(1)
    expect(got).toEqual([sysTap])
  })

  it('on a text: two reports of one touch are one tap; two touches are two', () => {
    f.push({ kind: 'tap', from: 'text' }, false)
    vi.advanceTimersByTime(50)
    f.push(sysTap, false)
    vi.advanceTimersByTime(400)
    f.push({ kind: 'tap', from: 'text' }, false)
    expect(got.length).toBe(2)
  })

  it('two taps on a list 400 ms apart are two', () => {
    f.push(listTap(0), true)
    vi.advanceTimersByTime(400)
    f.push(listTap(0), true)
    expect(got.length).toBe(2)
  })

  it('a hold reported twice is one; a release is never dropped', () => {
    f.push({ kind: 'hold', from: 'sys' }, false)
    f.push({ kind: 'hold', from: 'text' }, false)
    f.push({ kind: 'release', from: 'sys' }, false)
    f.push({ kind: 'release', from: 'text' }, false)
    expect(got.map((g) => g.kind)).toEqual(['hold', 'release', 'release'])
  })

  it('a double tap cancels a tap still waiting (its first half)', () => {
    f.push(sysTap, true)
    vi.advanceTimersByTime(50)
    f.push({ kind: 'double', from: 'sys' }, true)
    vi.advanceTimersByTime(500)
    expect(got.map((g) => g.kind)).toEqual(['double'])
  })

  it('scroll boundaries: one per 300 ms', () => {
    f.push({ kind: 'down', from: 'text' }, false)
    vi.advanceTimersByTime(100)
    f.push({ kind: 'down', from: 'text' }, false)
    vi.advanceTimersByTime(300)
    f.push({ kind: 'down', from: 'text' }, false)
    expect(got.length).toBe(2)
  })
})
