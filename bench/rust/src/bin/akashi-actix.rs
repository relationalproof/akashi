use actix_web::{App, Error, HttpResponse, HttpServer, web};
use akashi_bench::create_post;
use serde_json::Value;
use std::net::TcpListener;

async fn posts(
    path: web::Path<(String, String)>,
    body: Result<web::Json<Value>, Error>,
) -> HttpResponse {
    let (user, post) = path.into_inner();
    match create_post(&user, &post, body.as_ref().ok().map(|v| &v.0)) {
        Ok(value) => HttpResponse::Created()
            .insert_header(("x-route", "user-post"))
            .json(value),
        Err(error) => HttpResponse::BadRequest().json(error),
    }
}

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    assert_eq!(std::env::args().nth(1).as_deref(), Some("json"));
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let port = listener.local_addr()?.port();
    let server = HttpServer::new(|| {
        App::new().route("/v1/users/{id}/posts/{post_id}", web::post().to(posts))
    })
    .workers(1)
    .listen(listener)?
    .run();
    println!("{port}");
    server.await
}
