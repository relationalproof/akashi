use akashi_bench::create_post;
use ohkami::{FromRequest, prelude::*};
use serde_json::Value;

async fn posts(Path((user, id)): Path<(&str, &str)>, req: &Request) -> Response {
    // Intercept extractor errors to return the same JSON 400 as the other servers.
    let body = Json::<Value>::from_request(req).and_then(Result::ok);
    match create_post(user, id, body.as_ref().map(|v| &v.0)) {
        Ok(value) => Response::Created()
            .with_headers(|h| h.x("X-Route", "user-post"))
            .with_json(value),
        Err(error) => Response::BadRequest().with_json(error),
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() {
    assert_eq!(std::env::args().nth(1).as_deref(), Some("json"));
    let app = Ohkami::new(("/v1/users/:id/posts/:post_id".POST(posts),));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    println!("{}", listener.local_addr().unwrap().port());
    app.howl(listener).await;
}
