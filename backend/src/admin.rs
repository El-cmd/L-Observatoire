//! Administration page: who used L'Observatoire over any range of time, account by account, and a journal of what happened.
//! Only counts and dates: never the content of a message, a title or a file name.
use crate::{App, Error, session};
use axum::{
    Json,
    extract::{Query, State},
    http::{HeaderMap, StatusCode, header},
};
use serde::{Deserialize, Serialize};
use sqlx::FromRow;

type Time = chrono::DateTime<chrono::Utc>;

/// The longest journal sent to the page; older events of the range are left out.
const MAX_EVENTS: i64 = 1000;

/// From `debut` (included) to `fin` (excluded), any moment chosen on the page. Without `debut`: since midnight in
/// Paris, where the accounts live; without `fin`: until now.
#[derive(Deserialize)]
pub struct Range {
    debut: Option<Time>,
    fin: Option<Time>,
}

#[derive(Serialize, FromRow)]
struct Account {
    username: String,
    is_admin: bool,
    recherche_web: bool,
    created_at: Time,
    last_seen_at: Option<Time>,
    logins: i64,
    /// Conversations written in during the period, and those started during it.
    conversations: i64,
    new_conversations: i64,
    total_conversations: i64,
    images: i64,
    documents: i64,
    /// Images made in the Images tab.
    creations: i64,
    videos: i64,
    feedback: i64,
}

/// `kind`: connexion, conversation, image, document, creation, video, avis_positif, avis_negatif.
/// `detail`: the device of a login; `messages` and `nouvelle`: a conversation (written in during the period).
#[derive(Serialize, FromRow)]
struct Event {
    at: Time,
    username: String,
    kind: String,
    detail: String,
    messages: Option<i32>,
    nouvelle: Option<bool>,
}

/// Coarse label of the browser and its system, kept with each login. The full User-Agent is not stored.
pub fn device(headers: &HeaderMap) -> String {
    let agent = headers
        .get(header::USER_AGENT)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("")
        .to_ascii_lowercase();
    // Android and iOS also claim Linux and Mac OS: they are tested first. Edge and Opera also claim Chrome.
    let system = [("android", "Android"), ("iphone", "iPhone"), ("ipad", "iPad"), ("windows", "Windows"), ("mac os", "Mac"), ("linux", "Linux")]
        .into_iter()
        .find(|(needle, _)| agent.contains(needle))
        .map_or("", |(_, label)| label);
    let browser = [("edg/", "Edge"), ("opr/", "Opera"), ("firefox/", "Firefox"), ("chrome/", "Chrome"), ("safari/", "Safari")]
        .into_iter()
        .find(|(needle, _)| agent.contains(needle))
        .map_or("", |(_, label)| label);
    [system, browser].into_iter().filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" · ")
}

pub async fn activity(
    State(app): State<App>,
    headers: HeaderMap,
    Query(range): Query<Range>,
) -> Result<Json<serde_json::Value>, Error> {
    let user = session(&app, &headers, false).await?;
    if !user.is_admin {
        return Err(Error(StatusCode::FORBIDDEN, "Réservé à l’administrateur.".into()));
    }
    let debut: Time = match range.debut {
        Some(debut) => debut,
        None => sqlx::query_scalar("SELECT date_trunc('day', now() AT TIME ZONE 'Europe/Paris') AT TIME ZONE 'Europe/Paris'")
            .fetch_one(&app.db)
            .await?,
    };
    // A minute ahead: what is being done right now is counted.
    let fin = range.fin.unwrap_or_else(|| chrono::Utc::now() + chrono::Duration::minutes(1));
    if fin <= debut {
        return Err(Error::bad("La fin de la période doit être après son début."));
    }
    let accounts = sqlx::query_as::<_, Account>(
        "SELECT u.username, u.is_admin, u.recherche_web, u.created_at, u.last_seen_at,
           (SELECT count(*) FROM logins l WHERE l.user_id=u.id AND l.created_at>=$1 AND l.created_at<$2) AS logins,
           (SELECT count(*) FROM conversations c WHERE c.user_id=u.id AND c.updated_at>=$1 AND c.updated_at<$2) AS conversations,
           (SELECT count(*) FROM conversations c WHERE c.user_id=u.id AND c.created_at>=$1 AND c.created_at<$2) AS new_conversations,
           (SELECT count(*) FROM conversations c WHERE c.user_id=u.id) AS total_conversations,
           (SELECT count(*) FROM attachments a WHERE a.user_id=u.id AND a.created_at>=$1 AND a.created_at<$2 AND a.kind='image' AND a.generation IS NULL) AS images,
           (SELECT count(*) FROM attachments a WHERE a.user_id=u.id AND a.created_at>=$1 AND a.created_at<$2 AND a.kind='document') AS documents,
           (SELECT count(*) FROM attachments a WHERE a.user_id=u.id AND a.created_at>=$1 AND a.created_at<$2 AND a.kind='image' AND a.generation IS NOT NULL) AS creations,
           (SELECT count(*) FROM videos v WHERE v.user_id=u.id AND v.created_at>=$1 AND v.created_at<$2) AS videos,
           (SELECT count(*) FROM feedback f WHERE f.user_id=u.id AND f.created_at>=$1 AND f.created_at<$2) AS feedback
         FROM users u ORDER BY u.last_seen_at DESC NULLS LAST, u.username",
    )
    .bind(debut)
    .bind(fin)
    .fetch_all(&app.db)
    .await?;
    let events = sqlx::query_as::<_, Event>(
        "SELECT * FROM (
           SELECT l.created_at AS at, u.username, 'connexion' AS kind, l.device AS detail, NULL::int AS messages, NULL::bool AS nouvelle
             FROM logins l JOIN users u ON u.id=l.user_id WHERE l.created_at>=$1 AND l.created_at<$2
           UNION ALL
           SELECT c.updated_at, u.username, 'conversation', '', jsonb_array_length(c.messages), c.created_at>=$1
             FROM conversations c JOIN users u ON u.id=c.user_id WHERE c.updated_at>=$1 AND c.updated_at<$2
           UNION ALL
           SELECT a.created_at, u.username,
                  CASE WHEN a.kind='document' THEN 'document' WHEN a.generation IS NOT NULL THEN 'creation' ELSE 'image' END, '', NULL, NULL
             FROM attachments a JOIN users u ON u.id=a.user_id WHERE a.created_at>=$1 AND a.created_at<$2 AND a.kind IN ('image','document')
           UNION ALL
           SELECT v.created_at, u.username, 'video', '', NULL, NULL
             FROM videos v JOIN users u ON u.id=v.user_id WHERE v.created_at>=$1 AND v.created_at<$2
           UNION ALL
           SELECT f.created_at, u.username, CASE WHEN f.rating>0 THEN 'avis_positif' ELSE 'avis_negatif' END, '', NULL, NULL
             FROM feedback f JOIN users u ON u.id=f.user_id WHERE f.created_at>=$1 AND f.created_at<$2
         ) e ORDER BY at DESC LIMIT $3",
    )
    .bind(debut)
    .bind(fin)
    .bind(MAX_EVENTS)
    .fetch_all(&app.db)
    .await?;
    Ok(Json(serde_json::json!({"debut": debut, "fin": fin, "accounts": accounts, "events": events, "max_events": MAX_EVENTS})))
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    fn label(agent: &str) -> String {
        let mut headers = HeaderMap::new();
        headers.insert(header::USER_AGENT, HeaderValue::from_str(agent).unwrap());
        device(&headers)
    }

    #[test]
    fn device_labels_are_coarse() {
        assert_eq!(label("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36"), "Android · Chrome");
        assert_eq!(label("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"), "iPhone · Safari");
        assert_eq!(label("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36 OPR/140.0.0.0"), "Windows · Opera");
        assert_eq!(label("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"), "Windows · Edge");
        assert_eq!(label("Mozilla/5.0 (X11; Linux x86_64; rv:153.0) Gecko/20100101 Firefox/153.0"), "Linux · Firefox");
        assert_eq!(label("curl/8.5.0"), "");
        assert_eq!(device(&HeaderMap::new()), "");
    }
}
