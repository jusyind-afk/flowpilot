import {rank} from './sample.mjs'

/** Public mode uses only the four bundled documents. No network, keys or local history. */
export function retrieve(query: string): string {
  const text = query.trim()
  if (!text || [...query].length > 500) throw Error('Search needs 1–500 characters')
  return rank(text).map((hit, i) =>
    `[${i+1}] ${hit.source}:${hit.start_line}-${hit.end_line}\n${hit.text}`
  ).join('\n\n') || 'No matching passages.'
}
