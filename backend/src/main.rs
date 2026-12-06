mod admin;
mod attachments;
mod auth;
mod chat;
mod context;
mod creation;
mod documents;
mod ephemere;
mod feedback;
mod video;

use anyhow::{Context, Result};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, State},
    http::{HeaderMap, HeaderValue, StatusCode, header},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post, put},
};
use serde_json::json;
use sqlx::{PgPool, postgres::PgPoolOptions};
use std::{env, sync::Arc, time::Duration};
use tokio::sync::Semaphore;
use tower_http::trace::TraceLayer;

#[derive(Clone)]
pub struct App {
    pub db: PgPool,
    pub http: reqwest::Client,
    pub config: Arc<Config>,
    pub generations: Arc<Semaphore>,
    /// Documents whose pages are laid out by Qwen at the same time.
    pub documents: Arc<Semaphore>,
    /// Images asked to the image model at the same time (it makes one at a time and queues 4).
    pub images: Arc<Semaphore>,
    pub password_work: Arc<Semaphore>,
    pub dummy_hash: Arc<String>,
    pub shutdown: tokio::sync::watch::Receiver<bool>,
    pub token_counts: Arc<tokio::sync::Mutex<context::TokenCache>>,
    /// Answers being written, by conversation: the Stop button reaches them here.
    pub running: Arc<std::sync::Mutex<std::collections::HashMap<uuid::Uuid, chat::Running>>>,
    /// Answers of ephemeral chats (never saved), by the identifier their page chose.
    pub ephemeres: Arc<std::sync::Mutex<std::collections::HashMap<uuid::Uuid, ephemere::Running>>>,
    /// Wakes the video queue up when a video is added (see video.rs).
    pub videos: Arc<tokio::sync::Notify>,
}

pub struct Config {
    pub api_url: String,
    pub api_key: String,
    /// Orchestrator in front of Qwen for chat answers (tools such as the web search); empty: Qwen directly.
    pub orchestrator_url: String,
    pub orchestrator_key: String,
    pub model: String,
    /// Isolated service that re-encodes images sent by users.
    pub image_guard: String,
    /// Isolated service that opens documents sent by users.
    pub doc_guard: String,
    /// Image model of the Images tab, served by the same LiteLLM as Qwen, and the sizes it accepts.
    pub image_model: String,
    pub image_sizes: Vec<String>,
    /// Video model of the Video tab (empty: no Video tab), videos waiting or being made at most for the whole
    /// site, and how often the background task asks the video service.
    pub video_model: String,
    pub video_max_total: i64,
    pub video_poll: Duration,
    pub origin: String,
    pub secure_cookie: bool,
}

#[derive(Debug)]
pub struct Error(pub StatusCode, pub String);
impl Error {
    pub fn bad(message: &str) -> Self {
        Self(StatusCode::BAD_REQUEST, message.into())
    }
    pub fn unauthorized() -> Self {
        Self(
            StatusCode::UNAUTHORIZED,
            "Connecte-toi pour continuer.".into(),
        )
    }
    pub fn conflict() -> Self {
        Self(StatusCode::CONFLICT, "La conversation a changé ou une réponse est déjà en cours. Recharge-la avant de réessayer.".into())
    }
    pub fn missing() -> Self {
        Self(StatusCode::NOT_FOUND, "Conversation introuvable.".into())
    }
}
impl IntoResponse for Error {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"error": self.1}))).into_response()
    }
}
impl From<sqlx::Error> for Error {
    fn from(error: sqlx::Error) -> Self {
        tracing::error!(error = %error, "database operation failed");
        Self(
            StatusCode::SERVICE_UNAVAILABLE,
            "La base de données est temporairement indisponible.".into(),
        )
    }
}

pub async fn session(app: &App, headers: &HeaderMap, write: bool) -> Result<auth::Session, Error> {
    let token =
        auth::cookie_token(headers, app.config.secure_cookie).ok_or_else(Error::unauthorized)?;
    let found = sqlx::query_as::<_, auth::Session>(
        "SELECT s.token_hash,s.csrf_token,u.id AS user_id,u.username,u.is_admin,u.recherche_web,
           (u.last_seen_at IS NULL OR u.last_seen_at<now()-interval '5 minutes') AS stale
         FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=$1 AND s.expires_at>now()"
    ).bind(auth::digest(&token)).fetch_optional(&app.db).await?.ok_or_else(Error::unauthorized)?;
    // Last visit, for the administration page: written at most every 5 minutes per account.
    if found.stale {
        sqlx::query("UPDATE users SET last_seen_at=now() WHERE id=$1").bind(found.user_id).execute(&app.db).await?;
    }
    if write {
        auth::verify_origin(app, headers)?;
        use subtle::ConstantTimeEq;
        let supplied = headers
            .get("x-csrf-token")
            .and_then(|h| h.to_str().ok())
            .unwrap_or("");
        if !bool::from(found.csrf_token.as_bytes().ct_eq(supplied.as_bytes())) {
            return Err(Error(
                StatusCode::FORBIDDEN,
                "Jeton de sécurité invalide. Recharge la page.".into(),
            ));
        }
    }
    Ok(found)
}

async fn security(request: axum::extract::Request, next: Next) -> Response {
    let mut response = next.run(request).await;
    let headers = response.headers_mut();
    // Library images set their own private cache; everything else is never stored.
    if !headers.contains_key(header::CACHE_CONTROL) {
        headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    }
    headers.insert(
        "x-content-type-options",
        HeaderValue::from_static("nosniff"),
    );
    headers.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    response
}

async fn health(State(app): State<App>) -> Result<Json<serde_json::Value>, Error> {
    sqlx::query("SELECT 1").execute(&app.db).await?;
    Ok(Json(json!({"ok":true})))
}

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            env::var("RUST_LOG").unwrap_or_else(|_| "observatoire=info,tower_http=info".into()),
        )
        .init();
    if env::args().nth(1).as_deref() == Some("healthcheck") {
        reqwest::Client::new()
            .get("http://127.0.0.1:8080/api/health")
            .timeout(Duration::from_secs(3))
            .send()
            .await?
            .error_for_status()?;
        return Ok(());
    }
    let database_url = env::var("DATABASE_URL").context("DATABASE_URL is required")?;
    let db = PgPoolOptions::new()
        .max_connections(12)
        .acquire_timeout(Duration::from_secs(5))
        .connect(&database_url)
        .await
        .context("could not connect to PostgreSQL")?;
    sqlx::migrate!()
        .run(&db)
        .await
        .context("database migration failed")?;
    if let Some(command) = env::args().nth(1) {
        return auth::admin_command(&db, &command).await;
    }
    auth::bootstrap(&db).await?;
    // This deployment runs one API instance. Recover leases left by an API restart.
    sqlx::query("UPDATE conversations SET active_generation=NULL,generation_started_at=NULL WHERE active_generation IS NOT NULL").execute(&db).await?;
    // Documents being read when the API stopped: the reading is lost, they can be sent again.
    sqlx::query("UPDATE attachments SET status='failed',error='La lecture a été interrompue par une mise à jour du site. Renvoie le document.' WHERE status='reading'").execute(&db).await?;
    let origin = env::var("PUBLIC_ORIGIN")
        .unwrap_or_else(|_| "http://localhost:8080".into())
        .trim_end_matches('/')
        .to_string();
    let parsed = reqwest::Url::parse(&origin).context("invalid PUBLIC_ORIGIN")?;
    anyhow::ensure!(
        matches!(parsed.scheme(), "http" | "https")
            && parsed.host_str().is_some()
            && parsed.path() == "/"
            && parsed.query().is_none()
            && parsed.fragment().is_none()
            && parsed.username().is_empty(),
        "PUBLIC_ORIGIN must be an HTTP(S) origin without path or credentials"
    );
    let config = Config {
        api_url: env::var("QWEN_BASE_URL")
            .unwrap_or_default()
            .trim_end_matches('/')
            .to_string(),
        api_key: env::var("QWEN_API_KEY").unwrap_or_default(),
        orchestrator_url: env::var("ORCHESTRATEUR_URL")
            .unwrap_or_default()
            .trim_end_matches('/')
            .to_string(),
        orchestrator_key: env::var("ORCHESTRATEUR_TOKEN").unwrap_or_default(),
        model: env::var("QWEN_MODEL").unwrap_or_else(|_| "qwen3.8-27b-abliterated".into()),
        image_guard: env::var("IMAGE_GUARD_URL")
            .unwrap_or_else(|_| "http://image-guard:8080".into())
            .trim_end_matches('/')
            .to_string(),
        doc_guard: env::var("DOC_GUARD_URL")
            .unwrap_or_else(|_| "http://doc-guard:8080".into())
            .trim_end_matches('/')
            .to_string(),
        image_model: env::var("IMAGE_MODEL").unwrap_or_else(|_| "qwen-image-turbo".into()),
        image_sizes: env::var("IMAGE_SIZES").ok().filter(|v| !v.trim().is_empty()).unwrap_or_else(|| creation::DEFAULT_SIZES.into())
            .split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect(),
        video_model: env::var("VIDEO_MODEL").unwrap_or_else(|_| "wan2.2-i2v-a14b".into()).trim().to_string(),
        video_max_total: env::var("VIDEO_MAX_TOTAL").ok().and_then(|v| v.trim().parse().ok()).filter(|v: &i64| (1..=20).contains(v)).unwrap_or(2),
        video_poll: Duration::from_secs(env::var("VIDEO_POLL_SECONDS").ok().and_then(|v| v.trim().parse().ok()).filter(|v: &u64| (1..=60).contains(v)).unwrap_or(7)),
        secure_cookie: parsed.scheme() == "https",
        origin,
    };
    if !config.api_url.is_empty() {
        let url = reqwest::Url::parse(&config.api_url).context("invalid QWEN_BASE_URL")?;
        anyhow::ensure!(
            matches!(url.scheme(), "http" | "https") && url.host_str().is_some(),
            "QWEN_BASE_URL must be HTTP(S)"
        );
    }
    if !config.orchestrator_url.is_empty() {
        let url = reqwest::Url::parse(&config.orchestrator_url).context("invalid ORCHESTRATEUR_URL")?;
        anyhow::ensure!(
            matches!(url.scheme(), "http" | "https") && url.host_str().is_some() && !config.orchestrator_key.is_empty(),
            "ORCHESTRATEUR_URL must be HTTP(S) and ORCHESTRATEUR_TOKEN set"
        );
    }
    let (shutdown_tx, shutdown_rx) = tokio::sync::watch::channel(false);
    let app = App {
        shutdown: shutdown_rx,
        token_counts: Arc::new(tokio::sync::Mutex::new(std::collections::HashMap::new())),
        running: Arc::new(std::sync::Mutex::new(std::collections::HashMap::new())),
        ephemeres: Arc::new(std::sync::Mutex::new(std::collections::HashMap::new())),
        videos: Arc::new(tokio::sync::Notify::new()),
        db: db.clone(),
        http: reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(10))
            // Idle limit rather than a total one: a long answer keeps streaming for many minutes.
            // Non-streaming calls set their own total timeout.
            .read_timeout(Duration::from_secs(300))
            .build()?,
        config: Arc::new(config),
        generations: Arc::new(Semaphore::new(6)),
        documents: Arc::new(Semaphore::new(2)),
        images: Arc::new(Semaphore::new(3)),
        password_work: Arc::new(Semaphore::new(4)),
        dummy_hash: Arc::new(auth::hash_password("dummy-not-a-real-user-password".into()).await?),
    };
    let cleanup = db.clone();
    tokio::spawn(async move {
        let mut timer = tokio::time::interval(Duration::from_secs(3600));
        loop {
            timer.tick().await;
            let _ = sqlx::query("DELETE FROM sessions WHERE expires_at<now()")
                .execute(&cleanup)
                .await;
            let _ = sqlx::query(
                "DELETE FROM login_limits WHERE window_started_at<now()-interval '1 day'",
            )
            .execute(&cleanup)
            .await;
        }
    });
    if !app.config.api_url.is_empty() && !app.config.api_key.is_empty() {
        tokio::spawn(chat::name_untitled(app.clone()));
        // Videos waiting or being made when the API stopped are taken up again from the database.
        if !app.config.video_model.is_empty() { tokio::spawn(video::follow(app.clone())); }
    }
    let router = Router::new()
        .route("/api/health", get(health))
        .route("/api/auth/login", post(auth::login).layer(DefaultBodyLimit::max(8192)))
        .route("/api/auth/me", get(auth::me))
        .route("/api/admin/activity", get(admin::activity))
        .route("/api/auth/logout", post(auth::logout))
        .route("/api/auth/password", put(auth::change_password).layer(DefaultBodyLimit::max(8192)))
        .route("/api/conversations", get(chat::list).post(chat::create))
        .route("/api/conversations/import", post(chat::import))
        .route(
            "/api/conversations/{id}",
            get(chat::get_one).put(chat::update).delete(chat::delete),
        )
        .route("/api/conversations/{id}/generate", post(chat::generate))
        .route("/api/conversations/{id}/stop", post(chat::stop))
        .route("/api/conversations/{id}/feedback", get(feedback::conversation).put(feedback::answer).layer(DefaultBodyLimit::max(16 * 1024)))
        .route("/api/ephemere", post(ephemere::generate))
        .route("/api/ephemere/{id}/stop", post(ephemere::stop))
        .route("/api/conversations/{id}/title", put(chat::rename).layer(DefaultBodyLimit::max(8192)))
        .route("/api/attachments", get(attachments::list).post(attachments::upload).layer(DefaultBodyLimit::max(documents::MAX_UPLOAD)))
        .route("/api/attachments/{id}", get(attachments::file).delete(attachments::delete))
        .route("/api/attachments/{id}/thumbnail", get(attachments::thumbnail))
        .route("/api/attachments/{id}/feedback", put(feedback::image).layer(DefaultBodyLimit::max(16 * 1024)))
        .route("/api/attachments/{id}/status", get(attachments::status))
        .route("/api/attachments/{id}/text", get(attachments::text))
        .route("/api/attachments/{id}/conversations", get(attachments::conversations))
        .route("/api/creation", get(creation::config).post(creation::create).layer(DefaultBodyLimit::max(3 * 1024 * 1024)))
        .route("/api/creation/improve", post(creation::improve).layer(DefaultBodyLimit::max(64 * 1024)))
        .route("/api/creation/cutout", post(creation::cutout).layer(DefaultBodyLimit::max(16 * 1024)))
        .route("/api/creation/styles", post(creation::add_style).layer(DefaultBodyLimit::max(16 * 1024)))
        .route("/api/creation/styles/suggest", post(creation::suggest_style).layer(DefaultBodyLimit::max(16 * 1024)))
        .route("/api/creation/styles/{id}", put(creation::edit_style).delete(creation::delete_style).layer(DefaultBodyLimit::max(16 * 1024)))
        .route("/api/creation/styles/{id}/example", get(creation::style_example).post(creation::make_example))
        .route("/api/video", get(video::config).post(video::create).layer(DefaultBodyLimit::max(64 * 1024)))
        .route("/api/video/improve", post(video::improve).layer(DefaultBodyLimit::max(64 * 1024)))
        .route("/api/video/export", post(video::export).layer(DefaultBodyLimit::max(16 * 1024)))
        .route("/api/video/{id}", get(video::get_one).delete(video::delete))
        .route("/api/video/{id}/thumbnail", get(video::thumbnail))
        .route("/api/conversations/{id}/context", get(context::usage))
        .route("/api/conversations/{id}/compact", post(context::compact))
        .fallback(|| async { Error(StatusCode::NOT_FOUND, "Route introuvable.".into()) })
        .layer(DefaultBodyLimit::max(16 * 1024 * 1024))
        .layer(middleware::from_fn(security))
        .layer(TraceLayer::new_for_http())
        .with_state(app);
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8080").await?;
    tracing::info!("API ready on port 8080");
    axum::serve(listener, router)
        .with_graceful_shutdown(async move {
            #[cfg(unix)]
            {
                let mut terminate = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).expect("signal handler");
                tokio::select! { _ = tokio::signal::ctrl_c() => {}, _ = terminate.recv() => {} }
            }
            #[cfg(not(unix))]
            { let _ = tokio::signal::ctrl_c().await; }
            let _ = shutdown_tx.send(true);
        })
        .await?;
    db.close().await;
    Ok(())
}
