// What one glasses page is made of: a top line (head) and a body (a scrolling text, or a list the firmware moves the
// highlight through). Display: 576 x 288, 16 greens, one font; at most 999 bytes of text when a page is built, 2000
// in an update; a list holds 20 items of 63 bytes (the simulator's limits, as the firmware's: docs/GLASSES.md, DISPLAY).
// The homelab sends plain ASCII only, so a byte is a character.
import {
  CreateStartUpPageContainer, ListContainerProperty, ListItemContainerProperty, RebuildPageContainer, TextContainerProperty,
  type MenuContainerProperty,
} from '@evenrealities/even_hub_sdk'

export const WIDTH = 576
export const HEIGHT = 288
export const HEAD_H = 34
export const BODY_Y = 36
export const TEXT_BUILD_MAX = 999
export const TEXT_UPDATE_MAX = 2000
export const ITEM_H = 40 // a list line's height (the simulator)
export const ITEM_SLACK = 20 // room in case the glasses' lines are a little taller
export const LIST_MAX = 20
export const ITEM_MAX = 63
export const HEAD_MAX = 56

export type Body = { kind: 'text'; text: string } | { kind: 'list'; items: string[] }
export type Page = { head: string; body: Body }

// one id and name per container (unique on a page; a name is at most 16 characters)
export const HEAD = { id: 1, name: 'head' }
export const TEXT = { id: 2, name: 'body' }
export const LIST = { id: 3, name: 'list' }

// the OS menu (tap, then hold): its items' ids come back as menuItemClickEvent.itemID
export const MENU_HOME = 1
export const MENU_REFRESH = 2
export const MENU_WAITING = 3
export const MENU: MenuContainerProperty = {
  menuItems: [
    { itemName: 'Home', itemID: MENU_HOME },
    { itemName: 'Refresh', itemID: MENU_REFRESH },
    { itemName: 'Waiting on you', itemID: MENU_WAITING },
  ],
} as MenuContainerProperty

/** s in at most n characters, cut at a word near the end and marked "...". */
export function clip(s: string, n: number): string {
  if (s.length <= n) return s
  let cut = s.slice(0, n - 3)
  const space = Math.max(cut.lastIndexOf(' '), cut.lastIndexOf('\n'))
  if (space > n - 24) cut = cut.slice(0, space)
  return cut.trimEnd() + '...'
}

/** A list the firmware takes: LIST_MAX items, each one line of ITEM_MAX characters at most, and never empty. */
export function listItems(items: string[]): string[] {
  const out = items.slice(0, LIST_MAX).map((s) => clip(s.replace(/\s+/g, ' ').trim(), ITEM_MAX) || '-')
  return out.length ? out : ['-']
}

// Pages. A text scrolls one line a swipe on the glasses (the simulator), so a long one is cut into screens the app
// shows one at a time: a swipe past a screen's end (SCROLL_BOTTOM) shows the next. The wrapping copies the glasses'
// own, from the width of each character in their font, measured in Even's simulator (docs/GLASSES.md, THE FONT).
export const WRAP_PX = 554 // a line's width (the widest line seen on one line in the simulator)
export const SCREEN_LINES = 9 // lines the body shows (the simulator)
export const PAGE_LINES = 8 // lines a page uses: one spare, in case the glasses' lines differ a little
const WIDE = 12 // a character not measured
const WIDTHS: Record<string, number> = {}
for (const [w, chars] of [
  [17, '@'], [16, 'MWm'], [15, 'w&'], [14, '%#'], [13, 'AVXY'], [12, 'BDGHKNOPQRUZ03456789$?'],
  [11, 'CSabdghnpquvxy2'], [10, 'EFTceos-+=<>^~*"'], [9, 'Lkz_'], [8, 'J'], [7, 'fr1/\\'], [6, 't(){}'],
  [5, 'ijI.,; []'], [4, "l:'|!`"],
] as [number, string][]) for (const c of chars) WIDTHS[c] = w

export function textWidth(s: string): number {
  let w = 0
  for (const c of s) w += WIDTHS[c] ?? WIDE
  return w
}

/** A text's lines as the glasses wrap it: at spaces, a word longer than a line cut where it runs out. */
export function wrap(text: string, px = WRAP_PX): string[] {
  const out: string[] = []
  for (const para of text.split('\n')) {
    let line = ''
    for (const word of para.split(' ')) {
      const joined = line ? `${line} ${word}` : word
      if (textWidth(joined) <= px) {
        line = joined
        continue
      }
      if (line) out.push(line)
      line = word
      while (textWidth(line) > px) {
        let n = 1
        while (n < line.length && textWidth(line.slice(0, n + 1)) <= px) n++
        out.push(line.slice(0, n))
        line = line.slice(n)
      }
    }
    out.push(line)
  }
  return out
}

/** A text cut into screens: each at most PAGE_LINES lines, the last of them saying where you are
 *  ("page 1/3 ..."; more: what a swipe down does after the last one). One screen: the text as it is. */
export function pages(text: string, more = 'end'): string[] {
  const lines = wrap(text.replace(/\s+$/, ''))
  if (lines.length <= PAGE_LINES) return [text.replace(/\s+$/, '') || ' ']
  const per = PAGE_LINES - 1
  const chunks: string[][] = []
  for (let i = 0; i < lines.length;) {
    while (chunks.length && i < lines.length && !lines[i].trim()) i++ // (no screen starts with a blank line)
    if (i >= lines.length) break
    chunks.push(lines.slice(i, i + per))
    i += per
  }
  return chunks.map((c, i) => {
    const last = i === chunks.length - 1
    return `${c.join('\n')}\npage ${i + 1}/${chunks.length}: ${last ? more : 'swipe down for more'}`
  })
}

/** Whether going from page a to page b can be done with in-place text updates (no rebuild: no flicker, and the
 *  list's highlight stays where it is). */
export function sameLayout(a: Page, b: Page): boolean {
  if (a.body.kind !== b.body.kind) return false
  if (a.body.kind === 'list' && b.body.kind === 'list') {
    return a.body.items.length === b.body.items.length && a.body.items.every((x, i) => x === (b.body as { items: string[] }).items[i])
  }
  return true
}

/** The containers of a page (the text cut to what a build takes; the rest follows in an update). */
export function containers(page: Page): Record<string, unknown> {
  const head = new TextContainerProperty({
    xPosition: 0, yPosition: 0, width: WIDTH, height: HEAD_H, containerID: HEAD.id, containerName: HEAD.name,
    content: clip(page.head, HEAD_MAX), isEventCapture: 0, textColor: 3, paddingLength: 2,
  })
  const common = { xPosition: 0, yPosition: BODY_Y, width: WIDTH, height: HEIGHT - BODY_Y, isEventCapture: 1 }
  if (page.body.kind === 'list') {
    const items = listItems(page.body.items)
    // (the glasses center a list's lines in its box: a box as tall as the lines keeps a short list at the top)
    const height = Math.min(HEIGHT - BODY_Y, items.length * ITEM_H + ITEM_SLACK)
    const list = new ListContainerProperty({
      ...common, height, containerID: LIST.id, containerName: LIST.name, paddingLength: 2,
      itemContainer: new ListItemContainerProperty({ itemCount: items.length, itemName: items, isItemSelectBorderEn: 1 }),
    })
    return { containerTotalNum: 2, textObject: [head], listObject: [list], menuObject: MENU }
  }
  const text = new TextContainerProperty({
    ...common, containerID: TEXT.id, containerName: TEXT.name, paddingLength: 4,
    content: clip(page.body.text || ' ', TEXT_BUILD_MAX),
  })
  return { containerTotalNum: 2, textObject: [head, text], menuObject: MENU }
}

export function startPage(page: Page): CreateStartUpPageContainer {
  return new CreateStartUpPageContainer(containers(page) as Partial<CreateStartUpPageContainer>)
}

export function rebuildPage(page: Page): RebuildPageContainer {
  return new RebuildPageContainer(containers(page) as Partial<RebuildPageContainer>)
}
