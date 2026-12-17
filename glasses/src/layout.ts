// What one glasses page is made of: a top line (head), a body (a scrolling text, or a list the firmware moves the
// highlight through) and a bottom line (foot: what each gesture does here), each in its own box. Display: 576 x 288,
// 16 greens, one font; a text box takes at most 999 bytes when a page is built (2000 in an update), a list 20 items of
// 63 bytes, and a page over any of them is refused whole (the simulator's limits, as the firmware's: docs/GLASSES.md,
// DISPLAY). The limits count UTF-8 bytes: the font draws more than ASCII (THE FONT), and a symbol takes 2-3 bytes.
import {
  CreateStartUpPageContainer, ListContainerProperty, ListItemContainerProperty, RebuildPageContainer, TextContainerProperty,
  type MenuContainerProperty,
} from '@evenrealities/even_hub_sdk'

export const WIDTH = 576
export const HEIGHT = 288
// the boxes (px): the head and the foot one line each (27 px) inside a 1 px border and 3 px padding; the body between
export const HEAD_H = 36
export const GAP = 4
export const BODY_Y = HEAD_H + GAP
export const FOOT_H = 36
export const FOOT_Y = HEIGHT - FOOT_H
export const BODY_H = FOOT_Y - GAP - BODY_Y // 208: 7 lines of 27 px inside a 2 px border and 4 px padding
export const TEXT_BUILD_MAX = 999 // bytes
export const TEXT_UPDATE_MAX = 2000
export const ITEM_H = 40 // a list line's height (the simulator)
export const ITEM_SLACK = 20 // room in case the glasses' lines are a little taller
export const LIST_MAX = 20
export const ITEM_MAX = 63 // bytes
export const LINE_PX = 560 // the head's and the foot's width for text (576, less border and padding, and a margin)
export const ITEM_PX = 536 // a list line's (the simulator cut lines at about 553 px: its highlight box takes the rest)

export type Body = { kind: 'text'; text: string } | { kind: 'list'; items: string[] }
export type Page = { head: string; body: Body; foot: string }

// one id and name per container (unique on a page; a name is at most 16 characters)
export const HEAD = { id: 1, name: 'head' }
export const TEXT = { id: 2, name: 'body' }
export const LIST = { id: 3, name: 'list' }
export const FOOT = { id: 4, name: 'foot' }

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

const utf8 = new TextEncoder()

/** s's size in UTF-8 bytes (what the glasses' limits count). */
export function bytes(s: string): number {
  return utf8.encode(s).length
}

/** s in at most n bytes, cut at a word near the end and marked "…" (3 bytes). */
export function clip(s: string, n: number): string {
  if (bytes(s) <= n) return s
  const chars = [...s]
  let cut = ''
  let size = 0
  for (const c of chars) {
    const b = bytes(c)
    if (size + b > n - 3) break
    cut += c
    size += b
  }
  const space = Math.max(cut.lastIndexOf(' '), cut.lastIndexOf('\n'))
  if (space > 0 && space > cut.length - 24) cut = cut.slice(0, space)
  return cut.trimEnd() + '…'
}

/** One line in at most px wide (in the glasses' font), cut where it runs out and marked "…". */
export function fit(s: string, px: number): string {
  if (textWidth(s) <= px) return s
  const room = px - textWidth('…')
  let out = ''
  for (const c of s) {
    if (textWidth(out + c) > room) break
    out += c
  }
  return out.trimEnd() + '…'
}

/** A list the firmware takes: LIST_MAX items, each one line of ITEM_MAX bytes and ITEM_PX at most, never empty. */
export function listItems(items: string[]): string[] {
  const out = items.slice(0, LIST_MAX).map((s) => fit(clip(s.replace(/\s+/g, ' ').trim(), ITEM_MAX), ITEM_PX) || '-')
  return out.length ? out : ['-']
}

/** A top or bottom line: one line (its spaces kept: the foot's gaps), as wide as its box takes (and its bytes). */
export function oneLine(s: string): string {
  return fit(clip(s.replace(/\s*\n\s*/g, ' ').trim(), 240), LINE_PX)
}

// Pages. A text scrolls one line a swipe on the glasses (the simulator), so a long one is cut into screens the app
// shows one at a time: a swipe past a screen's end (SCROLL_BOTTOM) shows the next (the foot says which: "2/5"). The
// wrapping copies the glasses' own, from the width of each character in their font, measured in Even's simulator
// (docs/GLASSES.md, THE FONT); each screen's lines are sent as lines, so the glasses never wrap them otherwise.
export const WRAP_PX = 554 // a line's width (the widest line seen on one line in the simulator, less a margin)
export const SCREEN_LINES = 7 // lines the body shows (the simulator: 189 of its 196 px; an 8th brings a scroll bar)
export const PAGE_LINES = 7 // lines a page uses
const WIDE = 20 // a character not measured (the font's symbols are 20 px: never narrower than the glasses draw it)
const WIDTHS: Record<string, number> = {}
for (const [w, chars] of [
  // ASCII
  [17, '@'], [16, 'MWm'], [15, 'w&'], [14, '%#'], [13, 'AVXY'], [12, 'BDGHKNOPQRUZ03456789$?'],
  [11, 'CSabdghnpquvxy2'], [10, 'EFTceos-+=<>^~*"'], [9, 'Lkz_'], [8, 'J'], [7, 'fr1/\\'], [6, 't(){}'],
  [5, 'ijI.,; []'], [4, "l:'|!`"],
  // the rest of what the homelab sends (glasses.py GLYPHS); accented letters: their base letter's (width())
  [20, '─━│┃┌┐└┘├┤┬┴┼┏┓┗┛╭╮╯╰═▶◀▲▼▷◁△▽●○◎◆◇■□▣★☆♥♪ⓘ⇒'], [18, 'Æ©'], [17, '→←Œ'], [16, '¾'],
  [15, '—–æœ¶¼½€'], [14, '↑↓™'], [13, '£®Ø'], [12, '«»¢¥¿ðÐÞĐ'], [11, '§ßþøđ'], [10, '…×±÷'], [9, '•√Ł'],
  [8, '›‹²³º“”'], [7, '°'], [6, 'ł¹'], [5, '·‘’¡ı'],
] as [number, string][]) for (const c of chars) WIDTHS[c] = w

function width(c: string): number {
  const w = WIDTHS[c]
  if (w !== undefined) return w
  const base = c.normalize('NFD')[0] // (é: e's width; the simulator drew them within a pixel of it)
  return base !== c && WIDTHS[base] !== undefined ? WIDTHS[base] : WIDE
}

export function textWidth(s: string): number {
  let w = 0
  for (const c of s) w += width(c)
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
        const cs = [...line]
        let n = 1
        while (n < cs.length && textWidth(cs.slice(0, n + 1).join('')) <= px) n++
        out.push(cs.slice(0, n).join(''))
        line = cs.slice(n).join('')
      }
    }
    out.push(line)
  }
  return out
}

/** A text cut into screens of PAGE_LINES lines at most (the foot says where you are). One screen: the text as it is. */
export function pages(text: string): string[] {
  const lines = wrap(text.replace(/\s+$/, ''))
  if (lines.length <= PAGE_LINES) return [text.replace(/\s+$/, '') || ' ']
  const chunks: string[][] = []
  for (let i = 0; i < lines.length;) {
    while (chunks.length && i < lines.length && !lines[i].trim()) i++ // (no screen starts with a blank line)
    if (i >= lines.length) break
    chunks.push(lines.slice(i, i + PAGE_LINES))
    i += PAGE_LINES
  }
  return chunks.map((c) => c.join('\n'))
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

// the boxes' look: borders 0-15 (brightness), text 0-4
const BAR = { borderWidth: 1, borderColor: 6, borderRadius: 6, paddingLength: 3, isEventCapture: 0, textColor: 3 }

/** The containers of a page (the text cut to what a build takes; the rest follows in an update). */
export function containers(page: Page): Record<string, unknown> {
  const head = new TextContainerProperty({
    ...BAR, xPosition: 0, yPosition: 0, width: WIDTH, height: HEAD_H, containerID: HEAD.id, containerName: HEAD.name,
    content: oneLine(page.head) || ' ',
  })
  const foot = new TextContainerProperty({
    ...BAR, xPosition: 0, yPosition: FOOT_Y, width: WIDTH, height: FOOT_H, containerID: FOOT.id, containerName: FOOT.name,
    content: oneLine(page.foot) || ' ',
  })
  const common = { xPosition: 0, yPosition: BODY_Y, width: WIDTH, height: BODY_H, isEventCapture: 1 }
  if (page.body.kind === 'list') {
    const items = listItems(page.body.items)
    // (the glasses center a list's lines in its box: a box as tall as the lines keeps a short list at the top; no
    // border: the highlight's own box shows the line you are on)
    const height = Math.min(BODY_H, items.length * ITEM_H + ITEM_SLACK)
    const list = new ListContainerProperty({
      ...common, height, containerID: LIST.id, containerName: LIST.name, paddingLength: 2,
      itemContainer: new ListItemContainerProperty({ itemCount: items.length, itemName: items, isItemSelectBorderEn: 1 }),
    })
    return { containerTotalNum: 3, textObject: [head, foot], listObject: [list], menuObject: MENU }
  }
  const text = new TextContainerProperty({
    ...common, containerID: TEXT.id, containerName: TEXT.name, borderWidth: 2, borderColor: 10, borderRadius: 8,
    paddingLength: 4, content: clip(page.body.text || ' ', TEXT_BUILD_MAX),
  })
  return { containerTotalNum: 3, textObject: [head, text, foot], menuObject: MENU }
}

export function startPage(page: Page): CreateStartUpPageContainer {
  return new CreateStartUpPageContainer(containers(page) as Partial<CreateStartUpPageContainer>)
}

export function rebuildPage(page: Page): RebuildPageContainer {
  return new RebuildPageContainer(containers(page) as Partial<RebuildPageContainer>)
}
