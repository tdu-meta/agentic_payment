import { serve } from '@hono/node-server'

import { createApp } from './app.js'
import { loadConfig } from './config.js'

const config = loadConfig()
const app = createApp(config)

const server = serve({ fetch: app.fetch, port: config.port }, (info) => {
  console.log(`Paid summary publisher listening on http://localhost:${info.port}`)
})

for (const signal of ['SIGINT', 'SIGTERM'] as const) {
  process.on(signal, () => {
    server.close(() => process.exit(0))
  })
}
