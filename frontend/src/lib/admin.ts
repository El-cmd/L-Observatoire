/** Administration page: who used L'Observatoire over any range of time (counts and dates only, never what was written). */

export interface AdminAccount {
  username: string; is_admin: boolean; recherche_web: boolean; created_at: string; last_seen_at: string | null;
  /** Counted over the range, except total_conversations. */
  logins: number; conversations: number; new_conversations: number; total_conversations: number;
  images: number; documents: number; creations: number; videos: number; feedback: number;
}
export type EventKind = 'connexion' | 'conversation' | 'image' | 'document' | 'creation' | 'video' | 'avis_positif' | 'avis_negatif';
/** `detail`: the device of a login. `messages`, `nouvelle`: a conversation, counted at its last change. */
export interface AdminEvent { at: string; username: string; kind: EventKind; detail: string; messages: number | null; nouvelle: boolean | null }
export interface AdminActivity { debut: string; fin: string; accounts: AdminAccount[]; events: AdminEvent[]; max_events: number }
/** `fin` left out: until now. */
export interface Range { debut: Date; fin?: Date }

export type Preset = 'jour' | 'hier' | 'semaine' | 'mois' | 'tout';
export const PRESETS: {id: Preset; label: string}[] = [
  {id: 'jour', label: 'Aujourd’hui'}, {id: 'hier', label: 'Hier'}, {id: 'semaine', label: '7 jours'}, {id: 'mois', label: '30 jours'}, {id: 'tout', label: 'Tout'},
];

const startOfDay = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());
const daysBefore = (date: Date, days: number) => new Date(date.getFullYear(), date.getMonth(), date.getDate() - days);

/** Whole days in the browser's time: "7 jours" is today and the 6 days before. */
export function presetRange(preset: Preset, now = new Date()): Range {
  const today = startOfDay(now);
  switch (preset) {
    case 'jour': return {debut: today};
    case 'hier': return {debut: daysBefore(today, 1), fin: today};
    case 'semaine': return {debut: daysBefore(today, 6)};
    case 'mois': return {debut: daysBefore(today, 29)};
    case 'tout': return {debut: new Date(2026, 0, 1)};
  }
}

const pad = (value: number) => String(value).padStart(2, '0');
/** Value of an <input type="datetime-local">, in the browser's time. */
export const toInput = (date: Date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
export function fromInput(value: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export const query = (range: Range) => `debut=${encodeURIComponent(range.debut.toISOString())}${range.fin ? `&fin=${encodeURIComponent(range.fin.toISOString())}` : ''}`;

export const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count > 1 ? many : one}`;

const time = (date: Date) => date.toLocaleTimeString('fr-FR', {hour: '2-digit', minute: '2-digit'});
const daysBetween = (date: Date, now: Date) => Math.round((startOfDay(now).getTime() - startOfDay(date).getTime()) / 86_400_000);

/** "il y a 5 min", "hier à 21:26", "le 1 déc. à 17:33"… */
export function ago(iso: string | null, now = new Date()): string {
  if (!iso) return 'jamais';
  const date = new Date(iso);
  const minutes = Math.floor((now.getTime() - date.getTime()) / 60_000);
  if (minutes < 1) return 'à l’instant';
  if (minutes < 60) return `il y a ${minutes} min`;
  const days = daysBetween(date, now);
  if (!days) return `il y a ${Math.floor(minutes / 60)} h`;
  if (days === 1) return `hier à ${time(date)}`;
  return `le ${date.toLocaleDateString('fr-FR', {day: 'numeric', month: 'short', ...(date.getFullYear() !== now.getFullYear() ? {year: 'numeric'} : {})})} à ${time(date)}`;
}

/** Each type of action has its label and its colour (a tag in the journal, and a total above it). */
export const KINDS: Record<EventKind, {label: string; color: string}> = {
  connexion: {label: 'Connexion', color: '#7cb7ff'},
  conversation: {label: 'Conversation', color: '#d9d9d9'},
  image: {label: 'Image envoyée', color: '#6fd3e0'},
  document: {label: 'Document envoyé', color: '#e8cf6a'},
  creation: {label: 'Image créée', color: '#c3a6ff'},
  video: {label: 'Vidéo', color: '#ff9cc4'},
  avis_positif: {label: 'Avis positif', color: '#6fd8a8'},
  avis_negatif: {label: 'Avis négatif', color: '#ff8f84'},
};

export const kindLabel = (event: AdminEvent) => event.kind === 'conversation' && event.nouvelle ? 'Nouvelle conversation' : KINDS[event.kind].label;

/** What follows the tag: the device of a login, the size of a conversation. */
export function detail(event: AdminEvent): string {
  if (event.kind === 'connexion') return event.detail;
  if (event.kind === 'conversation') return event.messages ? plural(event.messages, 'message') : 'encore vide';
  return '';
}

/** How many events of each type, in the order of KINDS; types absent from the range are left out. */
export function totals(events: AdminEvent[]): {kind: EventKind; count: number}[] {
  return (Object.keys(KINDS) as EventKind[])
    .map(kind => ({kind, count: events.filter(event => event.kind === kind).length}))
    .filter(total => total.count);
}

/** One colour per account, different for each as long as there are fewer accounts than colours. Accounts are
 * taken in alphabetical order, so a colour stays with its account whatever the range. */
const USER_COLORS = ['#ffad7a', '#6fd8a8', '#c3a6ff', '#7cb7ff', '#ff9cc4', '#e8cf6a', '#6fd3e0', '#b5e07a', '#ff8f84', '#a9b8ff'];
export function userColors(usernames: string[]): Record<string, string> {
  return Object.fromEntries([...new Set(usernames)].sort().map((name, index) => [name, USER_COLORS[index % USER_COLORS.length]]));
}

/** Events grouped by day, newest first as the server sends them: "Aujourd’hui", "Hier", "Samedi 5 décembre". */
export function byDay(events: AdminEvent[], now = new Date()): {day: string; events: AdminEvent[]}[] {
  const groups: {day: string; events: AdminEvent[]}[] = [];
  for (const event of events) {
    const date = new Date(event.at);
    const days = daysBetween(date, now);
    const day = !days ? 'Aujourd’hui' : days === 1 ? 'Hier'
      : date.toLocaleDateString('fr-FR', {weekday: 'long', day: 'numeric', month: 'long', ...(date.getFullYear() !== now.getFullYear() ? {year: 'numeric'} : {})});
    if (groups.at(-1)?.day === day) groups.at(-1)!.events.push(event);
    else groups.push({day, events: [event]});
  }
  return groups;
}

export const eventTime = (iso: string) => time(new Date(iso));

/** Something was done during the range (a visit alone is not counted: it may be outside the range). */
export const active = (account: AdminAccount) =>
  account.logins + account.conversations + account.images + account.documents + account.creations + account.videos + account.feedback > 0;
