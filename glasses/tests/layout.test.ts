import { validateEvenHubPageContainer } from '@evenrealities/even_hub_sdk'
import { describe, expect, it } from 'vitest'
import {
  clip, containers, ITEM_MAX, LIST_MAX, listItems, PAGE_LINES, pages, sameLayout, TEXT_BUILD_MAX, textWidth, wrap, WRAP_PX,
  type Page,
} from '../src/layout'

type C = { isEventCapture?: number; content?: string; containerName?: string; itemContainer?: { itemName: string[]; itemCount: number } }

describe('layout', () => {
  it('clip cuts at a word and marks it', () => {
    expect(clip('short', 10)).toBe('short')
    const c = clip('the quick brown fox jumps over the lazy dog', 20)
    expect(c.length).toBeLessThanOrEqual(20)
    expect(c.endsWith('...')).toBe(true)
  })

  it('a list fits the firmware: 20 items of 63 bytes, never empty', () => {
    const many = Array.from({ length: 30 }, (_, i) => `item ${i} ${'x'.repeat(100)}`)
    const items = listItems(many)
    expect(items.length).toBe(LIST_MAX)
    expect(Math.max(...items.map((s) => s.length))).toBeLessThanOrEqual(ITEM_MAX)
    expect(listItems([])).toEqual(['-'])
    expect(listItems(['a\n  b'])).toEqual(['a b'])
  })

  for (const page of [
    { head: 'NUauto | 5/11 wk | 7/99', body: { kind: 'list', items: ['Waiting on you (2)', 'Today'] } },
    { head: 'A card', body: { kind: 'text', text: 'x '.repeat(900) } },
  ] as Page[]) {
    it(`the SDK's own checks pass a ${page.body.kind} page; one container takes input`, () => {
      const c = containers(page) as Record<string, unknown> & { textObject?: C[]; listObject?: C[] }
      expect(validateEvenHubPageContainer(c as never)).toEqual({ valid: true })
      const all = [...(c.textObject ?? []), ...(c.listObject ?? [])]
      expect(c.containerTotalNum).toBe(all.length)
      expect(all.filter((x) => x.isEventCapture === 1).length).toBe(1)
      expect(all.every((x) => (x.containerName ?? '').length <= 16)).toBe(true)
      for (const t of c.textObject ?? []) expect((t.content ?? '').length).toBeLessThanOrEqual(TEXT_BUILD_MAX)
      for (const l of c.listObject ?? []) expect(l.itemContainer?.itemCount).toBe(l.itemContainer?.itemName.length)
      expect((c.menuObject as { menuItems: unknown[] }).menuItems.length).toBe(3)
    })
  }

  it('same layout: text to text (updated in place); a list only when its items are the same', () => {
    const t = (text: string): Page => ({ head: 'h', body: { kind: 'text', text } })
    const l = (items: string[]): Page => ({ head: 'h', body: { kind: 'list', items } })
    expect(sameLayout(t('a'), t('b'))).toBe(true)
    expect(sameLayout(l(['a']), l(['a']))).toBe(true)
    expect(sameLayout(l(['a']), l(['b']))).toBe(false)
    expect(sameLayout(t('a'), l(['a']))).toBe(false)
  })

  it('wrap: as the simulator wraps (its lines, measured)', () => {
    expect(wrap("NOT CONFIRMED BY YOU (the agent's guesses: say No and ask it for its list):"))
      .toEqual(["NOT CONFIRMED BY YOU (the agent's guesses: say No and ask it", 'for its list):'])
    expect(wrap('Why: Linux and C fit; distributed systems experience is thin.')).toHaveLength(1)
    expect(wrap('Score: 112 = 92% match + 10 systems + 5 featured + 5 new')).toHaveLength(1)
    expect(textWidth('M'.repeat(20))).toBe(320) // (the simulator: 321 px)
    const lines = wrap('one two\n\n' + 'W'.repeat(80))
    expect(lines.slice(0, 2)).toEqual(['one two', ''])
    expect(lines.slice(2).join('')).toBe('W'.repeat(80))
    expect(lines.every((l) => textWidth(l) <= WRAP_PX)).toBe(true)
  })

  it('pages: a short text as it is; a long one in screens that fit, saying where you are', () => {
    expect(pages('Short.\nTwo lines.')).toEqual(['Short.\nTwo lines.'])
    const text = Array.from({ length: 40 }, (_, i) => `Line ${i + 1}: some words to make it a little longer than short.`)
      .join('\n\n')
    const ps = pages(text, 'swipe down for the next job')
    expect(ps.length).toBeGreaterThan(5)
    ps.forEach((p, i) => {
      const lines = wrap(p)
      expect(lines.length).toBeLessThanOrEqual(PAGE_LINES)
      expect(p.length).toBeLessThanOrEqual(TEXT_BUILD_MAX)
      expect(lines[0].trim()).not.toBe('') // (no screen starts blank)
      expect(lines[lines.length - 1]).toBe(`page ${i + 1}/${ps.length}: ${i === ps.length - 1 ? 'swipe down for the next job'
        : 'swipe down for more'}`)
    })
    const shown = ps.map((p) => p.split('\n').slice(0, -1).join('\n')).join('\n')
    for (let i = 1; i <= 40; i++) expect(shown).toContain(`Line ${i}: some words`)
  })
})
