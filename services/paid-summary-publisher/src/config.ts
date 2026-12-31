import { resolve } from 'node:path'

const addressPattern = /^0x[0-9a-fA-F]{40}$/
const pricePattern = /^(?:0|[1-9][0-9]*)(?:\.[0-9]{1,6})?$/

export type PublisherConfig = {
  adminToken: string
  currency: `0x${string}`
  dataDir: string
  port: number
  price: string
  realm: string
  recipient: `0x${string}`
  secretKey: string
}

export function loadConfig(
  env: NodeJS.ProcessEnv = process.env,
  cwd: string = process.cwd(),
): PublisherConfig {
  const port = parsePort(env.PORT ?? '3000')
  const recipient = requiredAddress('MPP_RECIPIENT', env.MPP_RECIPIENT)
  const currency = requiredAddress(
    'MPP_CURRENCY',
    env.MPP_CURRENCY ?? '0x20C000000000000000000000b9537d11c60E8b50',
  )
  const price = env.MPP_PRICE ?? '0.01'
  if (!pricePattern.test(price) || Number(price) <= 0) {
    throw new Error('MPP_PRICE must be a positive decimal with at most 6 decimal places.')
  }

  return {
    adminToken: requiredSecret('PUBLISHER_ADMIN_TOKEN', env.PUBLISHER_ADMIN_TOKEN, 16),
    currency,
    dataDir: resolve(cwd, env.PUBLISHER_DATA_DIR ?? 'data'),
    port,
    price,
    realm: env.MPP_REALM?.trim() || `localhost:${port}`,
    recipient,
    secretKey: requiredSecret('MPP_SECRET_KEY', env.MPP_SECRET_KEY, 32),
  }
}

function parsePort(value: string): number {
  const port = Number(value)
  if (!Number.isSafeInteger(port) || port < 1 || port > 65535) {
    throw new Error('PORT must be an integer between 1 and 65535.')
  }
  return port
}

function requiredAddress(name: string, value: string | undefined): `0x${string}` {
  if (!value || !addressPattern.test(value)) {
    throw new Error(`${name} must be a 20-byte 0x-prefixed address.`)
  }
  return value as `0x${string}`
}

function requiredSecret(name: string, value: string | undefined, minimum: number): string {
  if (!value || value.length < minimum) {
    throw new Error(`${name} must contain at least ${minimum} characters.`)
  }
  return value
}
