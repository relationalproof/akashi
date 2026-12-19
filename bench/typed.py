"""Generate one shared in-process driver from the CLI handler and POST cases."""
from pathlib import Path

from posts import workload


def sizes():
    return [len(case["JSON"].encode()) for case in workload()]


def driver(cases=None):
    # Use the same handler source for both library revisions. Keep the
    # expected wire bytes independent of the server's response encoder.
    cli = Path("cli/src/main.rt").read_text()
    start = cli.index("struct CreatePost")
    handler = cli[start:cli.index("fn application(", start)]
    route = next(line for line in cli.splitlines() if "api.group(" in line and "post_json::<CreatePost>" in line)
    lines = [handler, "fn main() {", "    let mut api = App::new();", route,
             "    let service = api.compile();"]
    for case in workload() if cases is None else cases:
        body = case["JSON"].encode()
        head = (f'POST {case["Path"]} HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n'
                f'Content-Length: {len(body)}\r\n\r\n').encode()
        response = case["Body"].encode()
        status = "201 Created\r\nX-Route: user-post" if case["Status"] == 201 else "400 Bad Request"
        expected = (f'HTTP/1.1 {status}\r\nContent-Type: application/json\r\n'
                    f'Content-Length: {len(response)}\r\n\r\n').encode() + response
        lines += [f'    let input: &[u8] = &{list(head + body)};',
                  f'    let expected: &[u8] = &{list(expected)};',
                  '    let m = measure(&service, input, input.len(), expected);',
                  f'    println!("{len(head)} {len(body)} {{}} {{}} {{}} {{}}", input.len(), m.0, m.1, m.2);']
    return "\n".join([*lines, "}", ""])
