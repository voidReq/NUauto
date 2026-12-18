// What NUauto's homelab page sends the glasses (src/nuauto/glasses.py builds it; docs/GLASSES.md). The server owns every
// word on screen; this app only draws it and sends back what you chose.

export const PROTOCOL = 4 // 2: voice answers (talk, voice items, reply screens); 3: text in the glasses' font (more than
//                           ASCII: docs/GLASSES.md, THE FONT) and items' icons; 4: Review's filters (an action's reload, a
//                           deck's own actions). Sent with every read (v=).

export type Act = { do: string; [key: string]: unknown }

/** Where a spoken answer goes: an assistant session (its slot and key), and the answer it adds to (clip: Add more). */
export type Talk = { slot: number; key: string; clip?: string }

/** A list item or an action. Exactly one of go / act / local / voice says what choosing it does. */
export type Item = {
  label: string
  go?: string // open this screen
  act?: Act // send this action
  confirm?: string // ask this first (Yes / No) before sending act
  local?: 'next' | 'back' | 'close' | 'cancel' | 'resend' // the next card / back one screen / close the deck / not this
  //                                                           (a Yes / No) / the clip not sent, again
  voice?: Talk // start talking (a tap stops), for this session
  icon?: string // what the line starts with (else one for what choosing it does: app.ts itemIcon)
}

export type Card = { id: string; title: string; text: string; actions: Item[] }

export type Attention = { count: number; text: string } | null

export type Screen = {
  id: string
  title: string
  kind: 'menu' | 'deck' | 'text'
  items?: Item[]
  cards?: Card[]
  text?: string
  actions?: Item[] // (text) what a tap offers; (deck) what the end of the cards offers (else Refresh and Back)
  hold?: { label: string; act: Act } // taken by holding the ring for HOLD_MS, never by a tap
  read_to_end?: boolean // the text must be scrolled to its end before the hold works
  talk?: Talk // (text) hold the ring and talk, let go to stop: the answer goes to this session (never with hold)
  poll: number // seconds between reads while shown; 0 = never
  attention: Attention
  version: string
  protocol: number
  source?: string
  total?: number
  more?: boolean // (deck) more cards after these
  empty?: string // (deck) what to say when there are none
}

export type ActResult = {
  toast?: string
  undo?: { label: string; act: Act }
  done?: string // a job decided: its card leaves the deck
  go?: string
  back?: boolean
  reload?: boolean // (after back) the screen under it changed (Review's filters): read it again from its start
  token?: string // (do: 'widget') the Dashboard widget's token
}
