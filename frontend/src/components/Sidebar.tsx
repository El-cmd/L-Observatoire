import {useEffect, useRef, useState} from 'react';
import type {Activity, Conversation, User} from '../types';
import {Icon} from './Icon';
import {install, useInstallPrompt} from '../hooks/useInstall';

export function Sidebar({user, chats, activity, currentId, libraryOpen, imagesOpen, onImages, videoOpen, onVideo, videoBusy, newsOpen, adminOpen, onAdmin, unreadNews, open, collapsed, navigating, canImport, importing, onClose, onNew, onLibrary, onNews,
  onSelect, onRename, onDelete, onImport, onPassword, onLogout}: {
  user: User; chats: Conversation[]; activity: Record<string, Activity>; currentId?: string; libraryOpen: boolean; onLibrary: () => void; imagesOpen: boolean; onImages: () => void;
  /** Video tab; `videoBusy`: a video of the account is waiting or being made. */
  videoOpen: boolean; onVideo: () => void; videoBusy: boolean; newsOpen: boolean; unreadNews: boolean; onNews: () => void;
  /** Administration page, offered to the administrator only. */
  adminOpen: boolean; onAdmin: () => void; open: boolean; collapsed: boolean; navigating: boolean;
  canImport: boolean; importing: boolean; onClose: () => void; onNew: () => void;
  onSelect: (id: string) => void; onRename: (id: string, title: string) => void; onDelete: (id: string) => void; onImport: () => void;
  onPassword: () => void; onLogout: () => void;
}) {
  const [accountOpen, setAccountOpen] = useState(false);
  const installable = useInstallPrompt();
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const cancelled = useRef(false);
  function startRename(chat: Conversation) {cancelled.current = false; setDraft(chat.title); setEditing(chat.id);}
  // Enter and Escape blur the field; the blur commits unless the edit was cancelled.
  function finishRename(chat: Conversation) {
    setEditing(null);
    if (!cancelled.current && draft.trim() && draft.trim() !== chat.title) onRename(chat.id, draft);
  }
  const account = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!accountOpen) return;
    function outside(event: MouseEvent) {if (!account.current?.contains(event.target as Node)) setAccountOpen(false);}
    function escape(event: KeyboardEvent) {if (event.key === 'Escape') setAccountOpen(false);}
    document.addEventListener('click', outside); document.addEventListener('keydown', escape);
    return () => {document.removeEventListener('click', outside); document.removeEventListener('keydown', escape);};
  }, [accountOpen]);
  const visible = chats.filter(chat => chat.message_count || chat.messages.length);
  return <aside className={`sidebar${open ? ' open' : ''}${collapsed ? ' collapsed' : ''}`} id="sidebar" aria-label="Conversations">
    <div className="sidebar-header"><a className="brand" id="brand" href="/" title="Accueil : nouveau chat" onClick={event => {
      // The home page is a new chat, without reloading; Ctrl/middle click still opens a tab.
      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault(); onNew();
    }}>L’Observatoire</a><button id="sidebar-close" type="button" className="icon-button" aria-label="Fermer la barre latérale" title="Fermer la barre latérale" onClick={onClose}><Icon name="sidebar"/></button></div>
    <button className="new-chat" id="new-chat" type="button" title="Ctrl / Cmd + Maj + N" disabled={navigating} onClick={onNew}><Icon name="new"/><span>Nouveau chat</span></button>
    <button className={`library-link${libraryOpen ? ' active' : ''}`} id="library-link" type="button" aria-current={libraryOpen ? 'page' : undefined} onClick={onLibrary}><Icon name="image"/><span>Bibliothèque</span></button>
    <button className={`library-link images-link${imagesOpen ? ' active' : ''}`} id="images-link" type="button" aria-current={imagesOpen ? 'page' : undefined} onClick={onImages}><Icon name="create"/><span>Images</span></button>
    <button className={`library-link video-link${videoOpen ? ' active' : ''}`} id="video-link" type="button" aria-current={videoOpen ? 'page' : undefined} onClick={onVideo}><Icon name="video"/><span>Vidéo</span>
      {videoBusy && <span className="history-activity" role="status" aria-label="Vidéo en cours" title="Vidéo en cours"/>}</button>
    <div className="history-label">Conversations</div>
    <div className="history" id="history" aria-label="Historique des conversations">
      {!visible.length && <p className="history-empty">Vos conversations apparaîtront ici.</p>}
      {visible.map(chat => <div className={`history-row${chat.id === currentId && !libraryOpen && !imagesOpen && !videoOpen && !newsOpen && !adminOpen ? ' active' : ''}`} key={chat.id}>
        {editing === chat.id
          ? <input className="history-rename" aria-label="Nouveau titre de la conversation" maxLength={80} autoFocus value={draft}
              onChange={event => setDraft(event.target.value)} onFocus={event => event.target.select()} onBlur={() => finishRename(chat)}
              onKeyDown={event => {
                if (event.key === 'Enter') {event.preventDefault(); event.currentTarget.blur();}
                if (event.key === 'Escape') {event.stopPropagation(); cancelled.current = true; event.currentTarget.blur();}
              }}/>
          : <button type="button" className="history-item" title={chat.title} onClick={() => onSelect(chat.id)} onDoubleClick={() => startRename(chat)}>{chat.title}</button>}
        {editing !== chat.id && <button type="button" className="rename-conversation" aria-label={`Renommer ${chat.title}`} title="Renommer la conversation" onClick={() => startRename(chat)}><Icon name="edit"/></button>}
        {activity[chat.id]
          ? <span className="history-activity" role="status" aria-label={activity[chat.id] === 'compacting' ? 'Résumé en cours' : 'Réponse en cours'} title={activity[chat.id] === 'compacting' ? 'Résumé en cours' : 'Réponse en cours'}/>
          : <button type="button" className="delete-conversation" aria-label={`Supprimer ${chat.title}`} title="Supprimer la conversation" onClick={() => onDelete(chat.id)}><Icon name="trash"/></button>}
      </div>)}
    </div>
    <div className="account-area" ref={account}>
      <div id="account-panel" className="account-panel" hidden={!accountOpen}>
        <button id="import-legacy" type="button" hidden={!canImport} disabled={importing} onClick={() => {setAccountOpen(false); onImport();}}>Importer les anciens chats de ce navigateur</button>
        <button id="install-app" type="button" hidden={!installable} onClick={() => {setAccountOpen(false); void install();}}>Installer l’application</button>
        {user.is_admin && <button id="admin-link" type="button" className={adminOpen ? 'active' : ''} onClick={() => {setAccountOpen(false); onAdmin();}}>Administration</button>}
        <button id="change-password" type="button" onClick={() => {setAccountOpen(false); onPassword();}}>Changer mon mot de passe</button>
        <button id="logout" type="button" onClick={() => {setAccountOpen(false); onLogout();}}>Se déconnecter</button>
      </div>
      <button className={`news-link${newsOpen ? ' active' : ''}`} id="news-link" type="button" aria-current={newsOpen ? 'page' : undefined} onClick={onNews}>
        <Icon name="news"/><span>Nouveautés</span>{unreadNews && <span className="news-unread" id="news-unread" role="status" aria-label="Nouveautés non lues" title="Nouveautés non lues"/>}
      </button>
      <button id="account-toggle" className="account-toggle" type="button" aria-label="Mon compte" aria-expanded={accountOpen} aria-controls="account-panel" onClick={() => setAccountOpen(value => !value)}>
        <Icon name="user"/><span id="account-name">{user.username}</span><span className="account-dots">···</span>
      </button>
    </div>
  </aside>;
}
