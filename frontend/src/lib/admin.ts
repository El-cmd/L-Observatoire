/** Administration page: who used L'Observatoire over a period (counts and dates only, never what was written). */

export type Periode = 'jour' | 'semaine' | 'mois';
export const PERIODES: {id: Periode; label: string}[] = [
  {id: 'jour', label: 'Aujourd’hui'}, {id: 'semaine', label: '7 jours'}, {id: 'mois', label: '30 jours'},
];

export interface AdminAccount {
  username: string; is_admin: boolean; recherche_web: boolean; created_at: string; last_seen_at: string | null;
  /** Counted over the period, except total_conversations. */
  logins: number; conversations: number; new_conversations: number; total_conversations: number;
  images: number; documents: number; creations: number; videos: number; feedback: number;
}
export type EventKind = 'connexion' | 'conversation' | 'image' | 'document' | 'creation' | 'video' | 'avis_positif' | 'avis_negatif';
/** `detail`: the device of a login. `messages`, `nouvelle`: a conversation written in during the period. */
export interface AdminEvent { at: string; username: string; kind: EventKind; detail: string; messages: number | null; nouvelle: boolean | null }
export interface AdminActivity { periode: Periode; since: string; accounts: AdminAccount[]; events: AdminEvent[]; max_events: number }

export const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count > 1 ? many : one}`;

const time = (date: Date) => date.toLocaleTimeString('fr-FR', {hour: '2-digit', minute: '2-digit'});
const dayStart = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
const daysBetween = (date: Date, now: Date) => Math.round((dayStart(now) - dayStart(date)) / 86_400_000);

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

export function describe(event: AdminEvent): string {
  switch (event.kind) {
    case 'connexion': return event.detail ? `Connexion · ${event.detail}` : 'Connexion';
    case 'conversation': {
      const what = event.nouvelle ? 'Nouvelle conversation' : 'Conversation reprise';
      return event.messages ? `${what} · ${plural(event.messages, 'message')}` : `${what}, encore vide`;
    }
    case 'image': return 'Image envoyée';
    case 'document': return 'Document envoyé';
    case 'creation': return 'Image créée';
    case 'video': return 'Vidéo demandée';
    case 'avis_positif': return 'Avis positif';
    case 'avis_negatif': return 'Avis négatif';
  }
}

/** Events grouped by day, newest first as the server sends them: "Aujourd’hui", "Hier", "samedi 5 décembre". */
export function byDay(events: AdminEvent[], now = new Date()): {day: string; events: AdminEvent[]}[] {
  const groups: {day: string; events: AdminEvent[]}[] = [];
  for (const event of events) {
    const date = new Date(event.at);
    const days = daysBetween(date, now);
    const day = !days ? 'Aujourd’hui' : days === 1 ? 'Hier' : date.toLocaleDateString('fr-FR', {weekday: 'long', day: 'numeric', month: 'long'});
    if (groups.at(-1)?.day === day) groups.at(-1)!.events.push(event);
    else groups.push({day, events: [event]});
  }
  return groups;
}

export const eventTime = (iso: string) => time(new Date(iso));

/** Something was done during the period (a visit alone is not counted: it may be older than the period). */
export const active = (account: AdminAccount) =>
  account.logins + account.conversations + account.images + account.documents + account.creations + account.videos + account.feedback > 0;
