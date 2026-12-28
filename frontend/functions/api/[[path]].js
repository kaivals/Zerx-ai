// Cloudflare Pages Function: forwards /api/* to the backend so the browser only ever
// talks to this origin. That keeps the refresh cookie first-party (Safari and Chrome
// block third-party cookies) and needs no CORS. Responses are streamed straight through
// (chat SSE, file downloads); time spent waiting on the backend is not Worker CPU time.
//
// Required Pages environment variable: BACKEND_ORIGIN, e.g. https://zerx-backend.onrender.com

const HOP_BY_HOP = ['connection', 'keep-alive', 'transfer-encoding', 'upgrade', 'host']

function unreachable(detail, status = 502) {
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: { 'content-type': 'application/json', 'x-zerx-proxy': 'unreachable', 'cache-control': 'no-store' },
  })
}

export async function onRequest({ request, env }) {
  const origin = (env.BACKEND_ORIGIN || '').replace(/\/+$/, '')
  if (!origin) return unreachable('BACKEND_ORIGIN is not configured for this deployment', 500)

  const url = new URL(request.url)
  const headers = new Headers(request.headers)
  HOP_BY_HOP.forEach((h) => headers.delete(h))
  headers.set('x-forwarded-host', url.host)
  headers.set('x-forwarded-proto', 'https')
  const ip = request.headers.get('cf-connecting-ip')
  if (ip) headers.set('x-forwarded-for', ip)

  let res
  try {
    res = await fetch(origin + url.pathname + url.search, {
      method: request.method,
      headers,
      body: ['GET', 'HEAD'].includes(request.method) ? undefined : request.body,
      redirect: 'manual',
    })
  } catch (e) {
    return unreachable('The ZERX server could not be reached')
  }

  // FastAPI never answers /api/* with HTML, and its 5xx are always JSON. Anything else
  // came from the hosting platform: Render's "waking up" page, a deploy, a suspension.
  // Tag it so the UI can say so (and retry) instead of parsing HTML as JSON.
  const type = res.headers.get('content-type') || ''
  if (type.includes('text/html') || (res.status >= 500 && !type.includes('json'))) {
    return unreachable('The ZERX server is starting up or unavailable', res.status)
  }
  return res
}
