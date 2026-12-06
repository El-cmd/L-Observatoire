import {type CSSProperties, useCallback, useEffect, useMemo, useState} from 'react';
import {type AdminActivity, type AdminAccount, KINDS, PRESETS, type Preset, type Range, active, ago, byDay, detail, eventTime, fromInput, kindLabel,
  plural, presetRange, toInput, totals, userColors} from '../lib/admin';
import {errorMessage} from '../lib/api';
import {Icon} from './Icon';

/** The colour of an account or of a type of action, read by the stylesheet. */
const tint = (color: string) => ({'--c': color}) as CSSProperties;

function User({name, color}: {name: string; color: string}) {
  return <span className="admin-user" style={tint(color)}><span className="admin-dot" aria-hidden="true"/>{name}</span>;
}

/** A count, or a dash when nothing happened: the busy cells stand out. */
const Count = ({value, title}: {value: number; title?: string}) => <td className={value ? 'count' : 'count none'} title={title}>{value || '–'}</td>;

function Row({account, color}: {account: AdminAccount; color: string}) {
  const files = account.images + account.documents;
  return <tr className={active(account) ? '' : 'idle'}>
    <th scope="row"><User name={account.username} color={color}/>{account.is_admin && <span className="admin-badge">admin</span>}</th>
    <td className="admin-seen" title={account.last_seen_at ? new Date(account.last_seen_at).toLocaleString('fr-FR') : undefined}>{ago(account.last_seen_at)}</td>
    <Count value={account.logins}/>
    <td className={account.conversations ? 'count' : 'count none'} title={`${plural(account.total_conversations, 'conversation')} en tout`}>
      {account.conversations || '–'}{account.new_conversations > 0 && <small> dont {account.new_conversations} nouv.</small>}</td>
    <Count value={files} title={`${plural(account.images, 'image')}, ${plural(account.documents, 'document')}`}/>
    <Count value={account.creations}/>
    <Count value={account.videos}/>
    <Count value={account.feedback}/>
  </tr>;
}

const when = (iso: string) => new Date(iso).toLocaleString('fr-FR', {weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit'});

/** Who used L'Observatoire over any range of time, for the administrator only. Never what was written. */
export function AdminView({load, onClose}: {load: (range: Range) => Promise<AdminActivity>; onClose: () => void}) {
  // A shortcut is worked out again at each loading ("Aujourd’hui" stays today); "tranche": the two fields below.
  const [choice, setChoice] = useState<Preset | 'tranche'>('jour');
  const [debut, setDebut] = useState(() => toInput(presetRange('jour').debut));
  const [fin, setFin] = useState(() => toInput(new Date()));
  const [data, setData] = useState<AdminActivity | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const range = useMemo((): Range | string => {
    if (choice !== 'tranche') return presetRange(choice);
    const from = fromInput(debut), to = fromInput(fin);
    if (!from || !to) return 'Choisissez une date et une heure de début et de fin.';
    return to > from ? {debut: from, fin: to} : 'La fin doit être après le début.';
  }, [choice, debut, fin]);
  const refresh = useCallback(async (signal?: {cancelled: boolean}) => {
    if (typeof range === 'string') {setError(range); return;}
    setLoading(true); setError('');
    try { const value = await load(range); if (!signal?.cancelled) setData(value); }
    catch (reason) { if (!signal?.cancelled) setError(errorMessage(reason)); }
    finally { if (!signal?.cancelled) setLoading(false); }
  }, [load, range]);
  useEffect(() => {
    // The fields change minute by minute while a date is typed: wait for a pause.
    const signal = {cancelled: false};
    const timer = setTimeout(() => {void refresh(signal);}, choice === 'tranche' ? 400 : 0);
    return () => {signal.cancelled = true; clearTimeout(timer);};
  }, [refresh, choice]);
  function pick(preset: Preset) {
    const value = presetRange(preset);
    setChoice(preset); setDebut(toInput(value.debut)); setFin(toInput(value.fin ?? new Date()));
  }
  const colors = useMemo(() => userColors(data?.accounts.map(account => account.username) ?? []), [data]);
  const busy = data?.accounts.filter(active) ?? [];
  const logins = data?.accounts.reduce((sum, account) => sum + account.logins, 0) ?? 0;
  const conversations = data?.accounts.reduce((sum, account) => sum + account.conversations, 0) ?? 0;
  return <section className="news admin" id="admin" aria-label="Administration">
    <header className="library-header">
      <h2>Administration</h2>
      <button type="button" className="icon-button" aria-label="Actualiser" title="Actualiser" disabled={loading} onClick={() => {void refresh();}}><Icon name="retry"/></button>
      <button type="button" className="icon-button" aria-label="Fermer l’administration" title="Fermer" onClick={onClose}><Icon name="close"/></button>
    </header>
    <div className="admin-range">
      <div className="admin-periods" role="radiogroup" aria-label="Période">
        {PRESETS.map(preset => <button key={preset.id} type="button" role="radio" aria-checked={choice === preset.id}
          className={choice === preset.id ? 'active' : ''} onClick={() => pick(preset.id)}>{preset.label}</button>)}
      </div>
      <div className={`admin-dates${choice === 'tranche' ? ' active' : ''}`}>
        <label>Du <input type="datetime-local" id="admin-debut" value={debut} max={fin} onChange={event => {setChoice('tranche'); setDebut(event.target.value);}}/></label>
        <label>au <input type="datetime-local" id="admin-fin" value={fin} min={debut} onChange={event => {setChoice('tranche'); setFin(event.target.value);}}/></label>
      </div>
    </div>
    {error && <p className="admin-error" role="alert">{error}</p>}
    {!data && !error && <p className="admin-note">Chargement…</p>}
    {data && <div className={loading ? 'admin-content loading' : 'admin-content'}>
      <p className="admin-summary">
        {busy.length ? <><strong>{plural(busy.length, 'compte actif', 'comptes actifs')}</strong> sur {data.accounts.length} · {plural(logins, 'connexion')} · {plural(conversations, 'conversation')}</>
          : 'Personne n’a utilisé L’Observatoire sur cette période.'}
        <span className="admin-span">Du {when(data.debut)} au {when(data.fin)}</span>
      </p>
      <div className="admin-table-wrap">
        <table className="admin-table">
          <thead><tr>
            <th scope="col">Compte</th><th scope="col">Dernière visite</th><th scope="col">Connexions</th><th scope="col">Conversations</th>
            <th scope="col">Fichiers</th><th scope="col">Images créées</th><th scope="col">Vidéos</th><th scope="col">Avis</th>
          </tr></thead>
          <tbody>{data.accounts.map(account => <Row key={account.username} account={account} color={colors[account.username]}/>)}</tbody>
        </table>
      </div>
      <h3 className="admin-heading">Journal</h3>
      {data.events.length > 0 && <ul className="admin-totals" aria-label="Actions par type">
        {totals(data.events).map(total => <li key={total.kind} className="admin-kind" style={tint(KINDS[total.kind].color)}>{KINDS[total.kind].label} <b>{total.count}</b></li>)}
      </ul>}
      {!data.events.length && <p className="admin-note">Rien sur cette période.</p>}
      {byDay(data.events).map(group => <div key={group.day} className="admin-day">
        <h4>{group.day}</h4>
        <ol className="admin-events">
          {group.events.map((event, index) => <li key={index} className="admin-event">
            <time dateTime={event.at}>{eventTime(event.at)}</time>
            <User name={event.username} color={colors[event.username] ?? '#d9d9d9'}/>
            <span className="admin-what"><span className="admin-kind" style={tint(KINDS[event.kind].color)}>{kindLabel(event)}</span>{detail(event) && <span className="admin-detail">{detail(event)}</span>}</span>
          </li>)}
        </ol>
      </div>)}
      {data.events.length >= data.max_events && <p className="admin-note">Seuls les {data.max_events} derniers événements de la période sont affichés.</p>}
      <p className="admin-note">Seuls des nombres et des heures sont montrés ici : jamais le contenu des conversations, leurs titres ni les fichiers. Une conversation est comptée à sa dernière modification. Les chats éphémères n’apparaissent pas, seule la dernière visite en garde la trace.</p>
    </div>}
  </section>;
}
