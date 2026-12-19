use akashi_bench::create_post;
use axum::{
    Json, Router,
    extract::{Path, rejection::JsonRejection},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::{get, post},
    serve::ListenerExt,
};
use hyper::server::conn::http1;
use hyper_util::{rt::TokioIo, service::TowerToHyperService};
use serde_json::Value;

async fn posts(
    Path((user, id)): Path<(String, String)>,
    body: Result<Json<Value>, JsonRejection>,
) -> Response {
    match create_post(&user, &id, body.as_ref().ok().map(|v| &v.0)) {
        Ok(value) => (StatusCode::CREATED, [("x-route", "user-post")], Json(value)).into_response(),
        Err(error) => (StatusCode::BAD_REQUEST, Json(error)).into_response(),
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let app = match std::env::args().nth(1).as_deref() {
        Some("overlap") => routes(true),
        Some("disjoint") => routes(false),
        Some("json") => Router::new().route("/v1/users/{id}/posts/{post_id}", post(posts)),
        _ => panic!("expected overlap, disjoint, or json"),
    };
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    println!("{}", listener.local_addr().unwrap().port());
    let mode = std::env::args().nth(2);
    if matches!(mode.as_deref(), Some("--flush-on" | "--flush-off")) {
        // Change only Hyper's flush policy in this pair. Both modes serve
        // the same Axum router and use a single Tokio thread with TCP_NODELAY.
        let mut http = http1::Builder::new();
        http.pipeline_flush(mode.as_deref() == Some("--flush-on"));
        loop {
            let (stream, _) = listener.accept().await.unwrap();
            stream.set_nodelay(true).unwrap();
            let conn =
                http.serve_connection(TokioIo::new(stream), TowerToHyperService::new(app.clone()));
            tokio::spawn(async move {
                if let Err(error) = conn.await {
                    eprintln!("{error}");
                }
            });
        }
    } else if mode.as_deref() == Some("--nodelay") {
        let listener = listener.tap_io(|s| s.set_nodelay(true).unwrap());
        axum::serve(listener, app).await.unwrap();
    } else {
        axum::serve(listener, app).await.unwrap();
    }
}

fn routes(overlap: bool) -> Router {
    let base = if overlap { "/users" } else { "/files" };
    let me = if overlap { "/users/me" } else { "/me" };
    let fallback = || async { "fallback" };
    let app = Router::new()
        .route("/", get(|| async { "Hello, Akashi!" }))
        .route("/health", get(|| async { "ok" }))
        .route(me, get(|| async { "me" }))
        .route(
            "/users/{id}",
            get(|Path(id): Path<String>| async move { id }),
        );
    // Axum rejects /users/{id} and /users/{*rest} in one match tree.
    let wildcard = Router::new()
        .route(&format!("{base}/{{*rest}}"), get(fallback))
        // Axum's catch-all requires a nonempty tail.
        .route(base, get(fallback))
        .route(&format!("{base}/"), get(fallback));
    if overlap {
        app.fallback_service(wildcard.fallback(not_found))
    } else {
        app.merge(wildcard).fallback(not_found)
    }
}

async fn not_found() -> (StatusCode, &'static str) {
    (StatusCode::NOT_FOUND, "not found")
}
