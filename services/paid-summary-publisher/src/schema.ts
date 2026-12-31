import { z } from 'zod'

export const slugSchema = z
  .string()
  .min(1)
  .max(80)
  .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/, 'Use a lowercase kebab-case slug.')

export const sourceSchema = z.object({
  title: z.string().trim().min(1).max(200),
  url: z.url(),
})

export const publicationInputSchema = z.object({
  abstract: z.string().trim().min(1).max(800),
  body: z.string().trim().min(1).max(100_000),
  researchedAt: z.iso.datetime({ offset: true }).optional(),
  sources: z.array(sourceSchema).max(100).default([]),
  title: z.string().trim().min(1).max(200),
})

export const publicationSchema = publicationInputSchema.extend({
  publishedAt: z.iso.datetime({ offset: true }),
  slug: slugSchema,
  version: z.number().int().positive(),
})

export type PublicationInput = z.infer<typeof publicationInputSchema>
export type Publication = z.infer<typeof publicationSchema>
