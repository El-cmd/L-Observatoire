import {describe as group, expect, it} from 'vitest';
import {type AdminAccount, type AdminEvent, active, ago, byDay, describe, plural} from './admin';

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
  it('describes events without their content', () => {
    expect(describe(event({detail: 'Android · Chrome'}))).toBe('Connexion · Android · Chrome');
    expect(describe(event({}))).toBe('Connexion');
    expect(describe(event({kind: 'conversation', messages: 6, nouvelle: true}))).toBe('Nouvelle conversation · 6 messages');
    expect(describe(event({kind: 'conversation', messages: 1, nouvelle: false}))).toBe('Conversation reprise · 1 message');
    expect(describe(event({kind: 'conversation', messages: 0, nouvelle: true}))).toBe('Nouvelle conversation, encore vide');
    expect(describe(event({kind: 'creation'}))).toBe('Image créée');
    expect(plural(2, 'connexion')).toBe('2 connexions');
  });
  it('groups the journal by day', () => {
    const groups = byDay([event({at: at(6, 9)}), event({at: at(6, 8)}), event({at: at(5, 12)}), event({at: at(3, 11)})], now);
    expect(groups.map(day => [day.day, day.events.length])).toEqual([['Aujourd’hui', 2], ['Hier', 1], ['jeudi 3 décembre', 1]]);
  });
  it('counts an account as active only if something was done in the period', () => {
    const account: AdminAccount = {username: 'jojo', is_admin: false, recherche_web: true, created_at: at(1, 9), last_seen_at: at(1, 9),
      logins: 0, conversations: 0, new_conversations: 0, total_conversations: 3, images: 0, documents: 0, creations: 0, videos: 0, feedback: 0};
    expect(active(account)).toBe(false);
    expect(active({...account, logins: 1})).toBe(true);
  });
});
