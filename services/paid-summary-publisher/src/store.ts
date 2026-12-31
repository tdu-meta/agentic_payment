import { randomUUID } from 'node:crypto'
import { mkdir, readFile, readdir, rename, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'

import {
  type Publication,
  type PublicationInput,
  publicationSchema,
  slugSchema,
} from './schema.js'

export class PublicationStore {
  constructor(private readonly directory: string) {}

  async list(): Promise<Publication[]> {
    await mkdir(this.directory, { recursive: true })
    const entries = await readdir(this.directory, { withFileTypes: true })
    const publications = await Promise.all(
      entries
        .filter((entry) => entry.isFile() && entry.name.endsWith('.json'))
        .map((entry) => this.read(entry.name.slice(0, -'.json'.length))),
    )
    return publications
      .filter((item): item is Publication => item !== null)
      .sort((left, right) => right.publishedAt.localeCompare(left.publishedAt))
  }

  async read(slug: string): Promise<Publication | null> {
    const parsedSlug = slugSchema.parse(slug)
    try {
      const raw = await readFile(this.pathFor(parsedSlug), 'utf8')
      return publicationSchema.parse(JSON.parse(raw))
    } catch (error) {
      if (isMissingFile(error)) return null
      throw error
    }
  }

  async write(slug: string, input: PublicationInput): Promise<Publication> {
    const parsedSlug = slugSchema.parse(slug)
    const current = await this.read(parsedSlug)
    const publication = publicationSchema.parse({
      ...input,
      publishedAt: new Date().toISOString(),
      slug: parsedSlug,
      version: (current?.version ?? 0) + 1,
    })

    await mkdir(this.directory, { recursive: true })
    const temporaryPath = join(this.directory, `.${parsedSlug}-${randomUUID()}.tmp`)
    try {
      await writeFile(temporaryPath, `${JSON.stringify(publication, null, 2)}\n`, {
        encoding: 'utf8',
        flag: 'wx',
        mode: 0o644,
      })
      await rename(temporaryPath, this.pathFor(parsedSlug))
    } finally {
      await rm(temporaryPath, { force: true })
    }
    return publication
  }

  private pathFor(slug: string): string {
    return join(this.directory, `${slug}.json`)
  }
}

function isMissingFile(error: unknown): boolean {
  return (
    error instanceof Error &&
    'code' in error &&
    (error as NodeJS.ErrnoException).code === 'ENOENT'
  )
}
