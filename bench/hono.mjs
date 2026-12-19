import { Hono } from 'hono'
import { serve } from '@hono/node-server'

const [table, mode, count, ...paths] = process.argv.slice(2)
const overlap = table === 'overlap'
const app = new Hono()
function get(id, pattern, handle) {
  handle.id = id
  app.get(pattern, handle)
}

if (table === 'json') {
  app.post('/v1/users/:id/posts/:post_id', async c => {
    let doc
    try {
      doc = await c.req.json()
    } catch {
      return c.json({ error: 'invalid JSON document', field: '' }, 400)
    }
    if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
      return c.json({ error: 'expected a JSON object', field: '' }, 400)
    }
    if (!Object.hasOwn(doc, 'title')) return c.json({ error: 'required field', field: 'title' }, 400)
    if (typeof doc.title !== 'string') return c.json({ error: 'expected a string', field: 'title' }, 400)
    if (doc.title.length > 65536 && [...doc.title].length > 65536) return c.json({ error: 'string length out of range', field: 'title' }, 400)
    c.header('X-Route', 'user-post')
    return c.json({ user: c.req.param('id'), post: c.req.param('post_id'), title: doc.title }, 201)
  })
} else {
  get(1, '/', c => c.text('Hello, Akashi!'))
  get(2, '/health', c => c.text('ok'))
  get(3, overlap ? '/users/me' : '/me', c => c.text('me'))
  get(4, '/users/:id', c => c.text(c.req.param('id')))
  get(5, overlap ? '/users/*' : '/files/*', c => c.text('fallback'))
}
app.notFound(c => c.text('not found', 404))

// Measure the default router directly, without allocating a Request or calling a handler.
function batch(paths, repeats) {
  let sum = 0
  for (let i = 0; i < repeats; i++) {
    for (const path of paths) {
      const matches = app.router.match('GET', path)[0]
      if (matches.length) sum += matches[0][0][0].id
    }
  }
  return sum
}

if (mode === 'router') {
  batch(paths, 20000)
  const start = process.hrtime.bigint()
  const sum = batch(paths, Number(count))
  console.log(String(process.hrtime.bigint() - start), sum)
} else if (typeof Bun !== "undefined") {
  const server = Bun.serve({ hostname: "127.0.0.1", port: 0, fetch: app.fetch })
  console.log(server.port)
} else {
  serve({ fetch: app.fetch, hostname: '127.0.0.1', port: 0 }, info => console.log(info.port))
}
