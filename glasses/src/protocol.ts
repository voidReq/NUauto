// What NUauto's homelab page sends the glasses (src/nuauto/glasses.py builds it; docs/GLASSES.md). The server owns every
// word on screen; this app only draws it and sends back what you chose.

export const PROTOCOL = 1

export type Act = { do: string; [key: string]: unknown }

/** A list item or an action. Exactly one of go / act / local says what choosing it does. */
export type Item = {
  label: string
  go?: string // open this screen
  act?: Act // send this action
  confirm?: string // ask this first (Yes / No) before sending act
  local?: 'next' | 'back' | 'close' | 'cancel' // the next card / back one screen / close the deck / not this (a Yes / No)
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
  actions?: Item[]
  hold?: { label: string; act: Act } // taken by holding the ring for HOLD_MS, never by a tap
  read_to_end?: boolean // the text must be scrolled to its end before the hold works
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
}
