import assert from 'node:assert/strict'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, test } from 'node:test'

import { createApp } from '../src/app.js'
import type { PublisherConfig } from '../src/config.js'

let dataDir: string
let config: PublisherConfig

beforeEach(async () => {
  dataDir = await mkdtemp(join(tmpdir(), 'paid-summary-publisher-'))
  config = {
    adminToken: 'test-admin-token-long-enough',
    currency: '0x20C000000000000000000000b9537d11c60E8b50',
    dataDir,
    port: 3000,
    price: '0.01',
    realm: 'publisher.test',
    recipient: '0x1111111111111111111111111111111111111111',
    secretKey: 'test-mpp-secret-key-at-least-32-characters',
  }
})

afterEach(async () => {
  await rm(dataDir, { force: true, recursive: true })
})

test('publishes metadata freely but gates the full summary with MPP', async () => {
  const app = createApp(config)
  const marker = 'PAID-CONTENT-MARKER'
  const publish = await app.request('/v1/summaries/machine-payments', {
    body: JSON.stringify({
      abstract: 'A short public abstract.',
      body: `# Full report\n\n${marker}`,
      sources: [{ title: 'Tempo', url: 'https://tempo.xyz' }],
      title: 'Machine payments research',
    }),
    headers: {
      Authorization: `Bearer ${config.adminToken}`,
      'Content-Type': 'application/json',
    },
    method: 'PUT',
  })
  assert.equal(publish.status, 201)

  const catalog = await app.request('/v1/summaries')
  assert.equal(catalog.status, 200)
  const catalogText = await catalog.text()
  assert.match(catalogText, /Machine payments research/)
  assert.doesNotMatch(catalogText, new RegExp(marker))

  const paid = await app.request('/v1/summaries/machine-payments')
  assert.equal(paid.status, 402)
  assert.match(paid.headers.get('WWW-Authenticate') ?? '', /^Payment /)
  assert.doesNotMatch(await paid.text(), new RegExp(marker))
})

test('rejects unauthorized publishing and increments versions atomically', async () => {
  const app = createApp(config)
  const payload = {
    abstract: 'Public abstract.',
    body: 'Paid body.',
    sources: [],
    title: 'Versioned research',
  }

  const unauthorized = await app.request('/v1/summaries/versioned', {
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
    method: 'PUT',
  })
  assert.equal(unauthorized.status, 401)

  for (const expectedVersion of [1, 2]) {
    const response = await app.request('/v1/summaries/versioned', {
      body: JSON.stringify(payload),
      headers: {
        Authorization: `Bearer ${config.adminToken}`,
        'Content-Type': 'application/json',
      },
      method: 'PUT',
    })
    assert.equal(response.status, expectedVersion === 1 ? 201 : 200)
    const body = (await response.json()) as { publication: { version: number } }
    assert.equal(body.publication.version, expectedVersion)
  }
})

test('returns 404 before issuing a payment challenge for an unknown summary', async () => {
  const app = createApp(config)
  const response = await app.request('/v1/summaries/does-not-exist')
  assert.equal(response.status, 404)
  assert.equal(response.headers.get('WWW-Authenticate'), null)
})

test('exposes payment metadata through OpenAPI discovery', async () => {
  const app = createApp(config)
  const response = await app.request('/openapi.json')
  assert.equal(response.status, 200)
  const document = (await response.json()) as {
    paths: Record<string, { get?: { 'x-payment-info'?: unknown } }>
  }
  assert.ok(document.paths['/v1/summaries/{slug}']?.get?.['x-payment-info'])
})
