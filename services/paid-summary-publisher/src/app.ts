import { timingSafeEqual } from 'node:crypto'

import type { MiddlewareHandler } from 'hono'
import { Hono } from 'hono'
import { Mppx, discovery, tempo } from 'mppx/hono'

import type { PublisherConfig } from './config.js'
import { type Publication, publicationInputSchema, slugSchema } from './schema.js'
import { PublicationStore } from './store.js'

type AppEnvironment = {
  Variables: {
    publication: Publication
  }
}

export function createApp(config: PublisherConfig) {
  const app = new Hono<AppEnvironment>()
  const store = new PublicationStore(config.dataDir)
  const payments = Mppx.create({
    methods: [
      tempo.charge({
        currency: config.currency,
        recipient: config.recipient,
      }),
    ],
    realm: config.realm,
    secretKey: config.secretKey,
  })
  const summaryPayment = payments.charge({
    amount: config.price,
    description: 'Full research summary with sources',
  })

  app.get('/', (c) =>
    c.json({
      catalog: '/v1/summaries',
      name: 'paid-summary-publisher',
      openapi: '/openapi.json',
    }),
  )

  app.get('/health', (c) => c.json({ status: 'ok' }))

  app.get('/v1/summaries', async (c) => {
    const publications = await store.list()
    c.header('Cache-Control', 'public, max-age=60')
    return c.json({
      items: publications.map((publication) => ({
        abstract: publication.abstract,
        endpoint: `/v1/summaries/${publication.slug}`,
        price: {
          amount: config.price,
          currency: config.currency,
          method: 'tempo',
        },
        publishedAt: publication.publishedAt,
        slug: publication.slug,
        sourceCount: publication.sources.length,
        title: publication.title,
        version: publication.version,
      })),
    })
  })

  app.put('/v1/summaries/:slug', adminOnly(config.adminToken), async (c) => {
    const parsedSlug = slugSchema.safeParse(c.req.param('slug'))
    if (!parsedSlug.success) {
      return c.json({ error: 'invalid_slug', issues: parsedSlug.error.issues }, 400)
    }

    let body: unknown
    try {
      body = await c.req.json()
    } catch {
      return c.json({ error: 'invalid_json' }, 400)
    }
    const parsedBody = publicationInputSchema.safeParse(body)
    if (!parsedBody.success) {
      return c.json({ error: 'invalid_summary', issues: parsedBody.error.issues }, 422)
    }

    const existing = await store.read(parsedSlug.data)
    const publication = await store.write(parsedSlug.data, parsedBody.data)
    c.header('Location', `/v1/summaries/${publication.slug}`)
    return c.json({ publication }, existing ? 200 : 201)
  })

  app.get(
    '/v1/summaries/:slug',
    loadPublication(store),
    summaryPayment,
    (c) => {
      c.header('Cache-Control', 'private, no-store')
      return c.json({ publication: c.get('publication') })
    },
  )

  discovery(app, payments, {
    info: {
      title: 'Paid Summary Publisher',
      version: '0.1.0',
    },
    routes: [
      {
        handler: summaryPayment,
        method: 'GET',
        path: '/v1/summaries/{slug}',
      },
    ],
  })

  app.notFound((c) => c.json({ error: 'not_found' }, 404))
  app.onError((error, c) => {
    console.error(error)
    return c.json({ error: 'internal_error' }, 500)
  })

  return app
}

function adminOnly(expectedToken: string): MiddlewareHandler {
  return async (c, next) => {
    const authorization = c.req.header('Authorization')
    const suppliedToken = authorization?.startsWith('Bearer ')
      ? authorization.slice('Bearer '.length)
      : ''
    if (!secureEqual(suppliedToken, expectedToken)) {
      c.header('WWW-Authenticate', 'Bearer realm="publisher-admin"')
      return c.json({ error: 'unauthorized' }, 401)
    }
    await next()
  }
}

function loadPublication(store: PublicationStore): MiddlewareHandler<AppEnvironment> {
  return async (c, next) => {
    const parsedSlug = slugSchema.safeParse(c.req.param('slug'))
    if (!parsedSlug.success) return c.json({ error: 'invalid_slug' }, 400)
    const publication = await store.read(parsedSlug.data)
    if (!publication) return c.json({ error: 'summary_not_found' }, 404)
    c.set('publication', publication)
    await next()
  }
}

function secureEqual(left: string, right: string): boolean {
  const leftBytes = Buffer.from(left)
  const rightBytes = Buffer.from(right)
  return leftBytes.length === rightBytes.length && timingSafeEqual(leftBytes, rightBytes)
}
