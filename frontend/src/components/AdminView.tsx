import {useCallback, useEffect, useState} from 'react';
import {type AdminActivity, type AdminAccount, PERIODES, type Periode, active, ago, byDay, describe, eventTime, plural} from '../lib/admin';
import {errorMessage} from '../lib/api';
import {Icon} from './Icon';

/** A count, or a dash when nothing happened: the busy cells stand out. */
const Count = ({value, title}: {value: number; title?: string}) => <td className={value ? 'count' : 'count none'} title={title}>{value || '–'}</td>;

function Row({account}: {account: AdminAccount}) {
  const files = account.images + account.documents;
  return <tr className={active(account) ? '' : 'idle'}>
    <th scope="row"><span className="admin-user">{account.username}</span>{account.is_admin && <span className="admin-badge">admin</span>}</th>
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

/** Who used L'Observatoire over a period, for the administrator only. Never what was written. */
export function AdminView({load, onClose}: {load: (periode: Periode) => Promise<AdminActivity>; onClose: () => void}) {
  const [periode, setPeriode] = useState<Periode>('jour');
  const [data, setData] = useState<AdminActivity | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const refresh = useCallback(async (signal?: {cancelled: boolean}) => {
    setLoading(true); setError('');
    try { const value = await load(periode); if (!signal?.cancelled) setData(value); }
    catch (reason) { if (!signal?.cancelled) setError(errorMessage(reason)); }
    finally { if (!signal?.cancelled) setLoading(false); }
  }, [load, periode]);
  useEffect(() => {
    const signal = {cancelled: false};
    void refresh(signal);
    return () => {signal.cancelled = true;};
  }, [refresh]);
  const shown = data?.periode === periode ? data : null;
  const busy = shown?.accounts.filter(active) ?? [];
  const logins = shown?.accounts.reduce((sum, account) => sum + account.logins, 0) ?? 0;
  const conversations = shown?.accounts.reduce((sum, account) => sum + account.conversations, 0) ?? 0;
  return <section className="news admin" id="admin" aria-label="Administration">
    <header className="library-header">
      <h2>Administration</h2>
      <button type="button" className="icon-button" aria-label="Actualiser" title="Actualiser" disabled={loading} onClick={() => {void refresh();}}><Icon name="retry"/></button>
      <button type="button" className="icon-button" aria-label="Fermer l’administration" title="Fermer" onClick={onClose}><Icon name="close"/></button>
    </header>
    <div className="admin-periods" role="radiogroup" aria-label="Période">
      {PERIODES.map(choice => <button key={choice.id} type="button" role="radio" aria-checked={periode === choice.id}
        className={periode === choice.id ? 'active' : ''} onClick={() => setPeriode(choice.id)}>{choice.label}</button>)}
    </div>
    {error && <p className="admin-error" role="alert">{error}</p>}
    {!shown && !error && <p className="admin-note">Chargement…</p>}
    {shown && <>
      <p className="admin-summary">
        {busy.length ? <><strong>{plural(busy.length, 'compte actif', 'comptes actifs')}</strong> sur {shown.accounts.length} · {plural(logins, 'connexion')} · {plural(conversations, 'conversation')}</>
          : 'Personne n’a utilisé L’Observatoire sur cette période.'}
      </p>
      <div className="admin-table-wrap">
        <table className="admin-table">
          <thead><tr>
            <th scope="col">Compte</th><th scope="col">Dernière visite</th><th scope="col">Connexions</th><th scope="col">Conversations</th>
            <th scope="col">Fichiers</th><th scope="col">Images créées</th><th scope="col">Vidéos</th><th scope="col">Avis</th>
          </tr></thead>
          <tbody>{shown.accounts.map(account => <Row key={account.username} account={account}/>)}</tbody>
        </table>
      </div>
      <h3 className="admin-heading">Journal</h3>
      {!shown.events.length && <p className="admin-note">Rien sur cette période.</p>}
      {byDay(shown.events).map(group => <div key={group.day} className="admin-day">
        <h4>{group.day}</h4>
        <ol className="admin-events">
          {group.events.map((event, index) => <li key={index} className={`admin-event ${event.kind}`}>
            <time dateTime={event.at}>{eventTime(event.at)}</time><span className="admin-user">{event.username}</span><span>{describe(event)}</span>
          </li>)}
        </ol>
      </div>)}
      {shown.events.length >= shown.max_events && <p className="admin-note">Seuls les {shown.max_events} derniers événements sont affichés.</p>}
      <p className="admin-note">Seuls des nombres et des heures sont montrés ici : jamais le contenu des conversations, leurs titres ni les fichiers. Les chats éphémères n’apparaissent pas, seule la dernière visite en garde la trace.</p>
    </>}
  </section>;
}
