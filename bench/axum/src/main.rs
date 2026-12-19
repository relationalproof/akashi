use axum::{Router, extract::Path, http::StatusCode, routing::get};

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let overlap = match std::env::args().nth(1).as_deref() {
        Some("overlap") => true,
        Some("disjoint") => false,
        _ => panic!("expected overlap or disjoint"),
    };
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
    let app = if overlap {
        app.fallback_service(wildcard.fallback(not_found))
    } else {
        app.merge(wildcard).fallback(not_found)
    };
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    println!("{}", listener.local_addr().unwrap().port());
    axum::serve(listener, app).await.unwrap();
}

async fn not_found() -> (StatusCode, &'static str) {
    (StatusCode::NOT_FOUND, "not found")
}
