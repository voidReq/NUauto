import { validateEvenHubPageContainer } from '@evenrealities/even_hub_sdk'
import { describe, expect, it } from 'vitest'
import {
  bytes, clip, containers, fit, ITEM_MAX, ITEM_PX, LINE_PX, LIST_MAX, listItems, oneLine, PAGE_LINES, pages, sameLayout,
  TEXT_BUILD_MAX, textWidth, wrap, WRAP_PX,
  type Page,
} from '../src/layout'

type C = { isEventCapture?: number; content?: string; containerName?: string; itemContainer?: { itemName: string[]; itemCount: number } }

describe('layout', () => {
  it('clip cuts at a word and marks it, counting UTF-8 bytes (what the glasses count)', () => {
    expect(clip('short', 10)).toBe('short')
    const c = clip('the quick brown fox jumps over the lazy dog', 20)
    expect(bytes(c)).toBeLessThanOrEqual(20)
    expect(c.endsWith('…')).toBe(true)
    expect(bytes('●')).toBe(3)
    const s = clip('● '.repeat(40), 63)
    expect(bytes(s)).toBeLessThanOrEqual(63)
    expect(s.length).toBeLessThan(40) // (characters: far fewer than 63)
  })

  it('a list fits the firmware: 20 items of 63 bytes, each within its line, never empty', () => {
    const many = Array.from({ length: 30 }, (_, i) => `item ${i} ${'x'.repeat(100)}`)
    const items = listItems(many)
    expect(items.length).toBe(LIST_MAX)
    expect(Math.max(...items.map(bytes))).toBeLessThanOrEqual(ITEM_MAX)
    expect(listItems(['▶ ' + '━'.repeat(40)]).every((x) => bytes(x) <= ITEM_MAX && textWidth(x) <= ITEM_PX)).toBe(true)
    expect(listItems(['▶ ' + 'M'.repeat(60)])[0]).toMatch(/^▶ M+…$/) // (wider than the line: cut, and it says so)
    expect(textWidth(listItems(['▶ ' + 'M'.repeat(60)])[0])).toBeLessThanOrEqual(ITEM_PX)
    expect(listItems([])).toEqual(['-'])
    expect(listItems(['a\n  b'])).toEqual(['a b'])
  })

  it('the top and bottom lines: one line, as wide as their box', () => {
    expect(oneLine('NUauto · 5/11 wk\n · 7/99')).toBe('NUauto · 5/11 wk · 7/99')
    const long = oneLine('▲▼ move   ● tap: choose   ●● back   '.repeat(4))
    expect(textWidth(long)).toBeLessThanOrEqual(LINE_PX)
    expect(long.endsWith('…')).toBe(true)
    expect(fit('iiii', 16)).toBe('i…')
    expect(fit('iii', 15)).toBe('iii')
  })

  it("symbols and accented letters have their widths (the simulator's)", () => {
    expect(textWidth('●▶─')).toBe(60)
    expect(textWidth('·')).toBe(5)
    expect(textWidth('é')).toBe(textWidth('e')) // (its base letter's)
    expect(textWidth('Ü')).toBe(textWidth('U'))
    expect(textWidth('✓')).toBe(20) // (not measured: as wide as the widest symbols)
    expect(wrap('─'.repeat(27))).toHaveLength(1) // (540 px: the rule the homelab draws)
    expect(wrap('─'.repeat(28))).toHaveLength(2)
  })

  for (const page of [
    { head: 'NUauto · 5/11 wk · 7/99', body: { kind: 'list', items: ['▶ Waiting on you (2)', '▶ Today'] }, foot: '▲▼ move' },
    { head: 'A card', body: { kind: 'text', text: 'x '.repeat(900) }, foot: '▼ more 1/2' },
    { head: 'Symbols', body: { kind: 'text', text: '● '.repeat(900) }, foot: '' },
  ] as Page[]) {
    it(`the SDK's own checks pass a ${page.body.kind} page; one container takes input`, () => {
      const c = containers(page) as Record<string, unknown> & { textObject?: C[]; listObject?: C[] }
      expect(validateEvenHubPageContainer(c as never)).toEqual({ valid: true })
      const all = [...(c.textObject ?? []), ...(c.listObject ?? [])]
      expect(c.containerTotalNum).toBe(all.length)
      expect(all.filter((x) => x.isEventCapture === 1).length).toBe(1)
      expect(all.every((x) => (x.containerName ?? '').length <= 16)).toBe(true)
      for (const t of c.textObject ?? []) expect(bytes(t.content ?? '')).toBeLessThanOrEqual(TEXT_BUILD_MAX)
      for (const t of c.textObject ?? []) expect(t.content).not.toBe('') // (an empty box: a space)
      for (const l of c.listObject ?? []) expect(l.itemContainer?.itemCount).toBe(l.itemContainer?.itemName.length)
      expect((c.menuObject as { menuItems: unknown[] }).menuItems.length).toBe(3)
    })
  }

  it('same layout: text to text (updated in place); a list only when its items are the same', () => {
    const t = (text: string): Page => ({ head: 'h', body: { kind: 'text', text }, foot: 'f' })
    const l = (items: string[]): Page => ({ head: 'h', body: { kind: 'list', items }, foot: 'f' })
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

  it('pages: a short text as it is; a long one in screens that fit (the foot says where you are)', () => {
    expect(pages('Short.\nTwo lines.')).toEqual(['Short.\nTwo lines.'])
    const text = Array.from({ length: 40 }, (_, i) => `Line ${i + 1}: some words to make it a little longer than short.`)
      .join('\n\n')
    const ps = pages(text)
    expect(ps.length).toBeGreaterThan(5)
    ps.forEach((p) => {
      const lines = wrap(p)
      expect(lines.length).toBeLessThanOrEqual(PAGE_LINES)
      expect(bytes(p)).toBeLessThanOrEqual(TEXT_BUILD_MAX)
      expect(lines[0].trim()).not.toBe('') // (no screen starts blank)
    })
    const shown = ps.join('\n')
    for (let i = 1; i <= 40; i++) expect(shown).toContain(`Line ${i}: some words`)
  })
})
