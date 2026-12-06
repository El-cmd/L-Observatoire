import {describe as group, expect, it} from 'vitest';
import {type AdminAccount, type AdminEvent, active, ago, byDay, detail, fromInput, kindLabel, plural, presetRange, query, toInput, totals, userColors} from './admin';

const now = new Date(2026, 11, 6, 10, 0);
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute).toISOString();
const event = (overrides: Partial<AdminEvent>): AdminEvent =>
  ({at: at(6, 9), username: 'vloth', kind: 'connexion', detail: '', messages: null, nouvelle: null, ...overrides});

group('administration', () => {
  it('says when an account was last seen', () => {
    expect(ago(null, now)).toBe('jamais');
    expect(ago(at(6, 9, 59), now)).toBe('il y a 1 min');
    expect(ago(at(6, 7, 30), now)).toBe('il y a 2 h');
    expect(ago(at(5, 21, 26), now)).toMatch(/^hier à 21:26$/);
    expect(ago(at(1, 17, 33), now)).toMatch(/^le 1 déc\.? à 17:33$/);
  });
  it('turns the shortcuts into whole days, until now', () => {
    expect(presetRange('jour', now)).toEqual({debut: new Date(2026, 11, 6)});
    expect(presetRange('hier', now)).toEqual({debut: new Date(2026, 11, 5), fin: new Date(2026, 11, 6)});
    expect(presetRange('semaine', now).debut).toEqual(new Date(2026, 10, 30));
    expect(presetRange('mois', now).debut).toEqual(new Date(2026, 10, 7));
  });
  it('reads and writes the date fields to the minute', () => {
    expect(toInput(new Date(2026, 11, 5, 8, 7))).toBe('2026-12-05T08:07');
    expect(fromInput('2026-12-05T08:07')).toEqual(new Date(2026, 11, 5, 8, 7));
    expect(fromInput('')).toBeNull();
    expect(fromInput('hier')).toBeNull();
    expect(query({debut: new Date(Date.UTC(2026, 11, 5, 23))})).toBe('debut=2026-12-05T23%3A00%3A00.000Z');
    expect(query({debut: new Date(Date.UTC(2026, 11, 5)), fin: new Date(Date.UTC(2026, 11, 6))})).toContain('&fin=2026-12-06T00%3A00%3A00.000Z');
  });
  it('names each action without its content', () => {
    expect([kindLabel(event({})), detail(event({detail: 'Android · Chrome'}))]).toEqual(['Connexion', 'Android · Chrome']);
    expect([kindLabel(event({kind: 'conversation', messages: 6, nouvelle: true})), detail(event({kind: 'conversation', messages: 6, nouvelle: true}))])
      .toEqual(['Nouvelle conversation', '6 messages']);
    expect(detail(event({kind: 'conversation', messages: 1, nouvelle: false}))).toBe('1 message');
    expect(detail(event({kind: 'conversation', messages: 0, nouvelle: true}))).toBe('encore vide');
    expect(kindLabel(event({kind: 'creation'}))).toBe('Image créée');
    expect(plural(2, 'connexion')).toBe('2 connexions');
    expect(totals([event({}), event({kind: 'video'}), event({})])).toEqual([{kind: 'connexion', count: 2}, {kind: 'video', count: 1}]);
  });
  it('gives each account its own colour, whatever the order', () => {
    const colors = userColors(['vloth', 'jojo', 'jibouille', 'milf-hunter']);
    expect(new Set(Object.values(colors)).size).toBe(4);
    expect(userColors(['milf-hunter', 'jibouille', 'vloth', 'jojo'])).toEqual(colors);
  });
  it('groups the journal by day', () => {
    const groups = byDay([event({at: at(6, 9)}), event({at: at(6, 8)}), event({at: at(5, 12)}), event({at: at(3, 11)})], now);
    expect(groups.map(day => [day.day, day.events.length])).toEqual([['Aujourd’hui', 2], ['Hier', 1], ['jeudi 3 décembre', 1]]);
  });
  it('counts an account as active only if something was done in the range', () => {
    const account: AdminAccount = {username: 'jojo', is_admin: false, recherche_web: true, created_at: at(1, 9), last_seen_at: at(1, 9),
      logins: 0, conversations: 0, new_conversations: 0, total_conversations: 3, images: 0, documents: 0, creations: 0, videos: 0, feedback: 0};
    expect(active(account)).toBe(false);
    expect(active({...account, logins: 1})).toBe(true);
  });
});
