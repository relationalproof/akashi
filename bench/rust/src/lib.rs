// Both Rust servers validate the same JSON value and serialize fields in wire order.
use serde::Serialize;
use serde_json::Value;

#[derive(Serialize)]
pub struct Post<'a> {
    user: &'a str,
    post: &'a str,
    title: &'a str,
}

#[derive(Serialize)]
pub struct Invalid {
    error: &'static str,
    field: &'static str,
}

pub fn create_post<'a>(
    user: &'a str,
    post: &'a str,
    body: Option<&'a Value>,
) -> Result<Post<'a>, Invalid> {
    let fields = body
        .ok_or(Invalid {
            error: "invalid JSON document",
            field: "",
        })?
        .as_object()
        .ok_or(Invalid {
            error: "expected a JSON object",
            field: "",
        })?;
    let title = fields
        .get("title")
        .ok_or(Invalid {
            error: "required field",
            field: "title",
        })?
        .as_str()
        .ok_or(Invalid {
            error: "expected a string",
            field: "title",
        })?;
    if title.len() > 65536 && title.chars().count() > 65536 {
        return Err(Invalid {
            error: "string length out of range",
            field: "title",
        });
    }
    Ok(Post { user, post, title })
}
