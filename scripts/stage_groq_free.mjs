/* Vercel-only admission for an operator-confirmed Free Groq organization.
 * A catalog request consumes no generation tokens. Never infer billing status
 * from authentication, and never expose the secret or provider response body.
 */
import { createHash } from 'node:crypto'
import { mkdir, rm, writeFile } from 'node:fs/promises'
import { pathToFileURL } from 'node:url'

const candidates = ['openai/gpt-oss-120b', 'openai/gpt-oss-20b']
const output = 'backend/markinit/_verified_groq_free.json'
const tokenizerDir = 'backend/markinit/_tokenizer_cache'
const vocabulary = 'https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken'
const vocabularyHash = '446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d'
const vocabularyPath = `${tokenizerDir}/${createHash('sha1').update(vocabulary).digest('hex')}`
// Conservative shared organization ceilings, below published Free model limits.
// The application's shared daily combined-token ledger is also enforced.
const maximum = [20, 6000, 300]
const validQuota = quota => Array.isArray(quota) && quota.length === 3
  && quota.every((value, i) => Number.isSafeInteger(value) && value > 0 && value <= maximum[i])

async function boundedBody(response, maxBytes) {
  const reader = response.body.getReader()
  const chunks = []
  let length = 0
  for (;;) {
    const { value, done } = await reader.read()
    if (done) return Buffer.concat(chunks)
    length += value.byteLength
    if (length > maxBytes) {
      await reader.cancel()
      throw new Error('Response exceeds byte limit')
    }
    chunks.push(value)
  }
}

export async function stageTokenizer(fetcher = fetch) {
  const response = await fetcher(vocabulary, { redirect: 'error', signal: AbortSignal.timeout(15000) })
  if (!response.ok) throw new Error('Tokenizer data unavailable')
  const body = await boundedBody(response, 4_000_000)
  if (createHash('sha256').update(body).digest('hex') !== vocabularyHash) throw new Error('Tokenizer data hash mismatch')
  await mkdir(tokenizerDir, { recursive: true })
  await writeFile(vocabularyPath, body)
}

export async function profile(env, fetcher = fetch) {
  if (env.MARKINIT_GROQ_FREE_CONFIRMED !== '1') return null
  const key = (env.MARKINIT_GROQ_API_KEY || env.GROQ_API_KEY || '').trim()
  if (!key) throw new Error('Groq secret absent')
  const policy = env.MARKINIT_GROQ_FREE_QUOTAS
    ? JSON.parse(env.MARKINIT_GROQ_FREE_QUOTAS)
    : { account_limits: maximum, model_limits: Object.fromEntries(candidates.map(id => [id, maximum])) }
  if (!validQuota(policy.account_limits) || !policy.model_limits || Array.isArray(policy.model_limits)
      || Object.keys(policy.model_limits).some(id => !candidates.includes(id))
      || Object.values(policy.model_limits).some(limit => !validQuota(limit))) {
    throw new Error('Invalid conservative Groq limits')
  }
  const res = await fetcher('https://api.groq.com/openai/v1/models', {
    headers: { Authorization: 'Bearer ' + key },
    redirect: 'error', signal: AbortSignal.timeout(10000),
  })
  if (!res.ok) throw new Error('Groq model catalog unavailable')
  const data = JSON.parse(await boundedBody(res, 1_000_000))
  if (!Array.isArray(data.data)) throw new Error('Invalid catalog')
  const available = new Set(data.data.filter(model => model.active !== false).map(model => model.id))
  const model_limits = Object.fromEntries(candidates.filter(id => available.has(id) && policy.model_limits[id])
    .map(id => [id, policy.model_limits[id]]))
  if (!Object.keys(model_limits).length) throw new Error('No approved Groq models available')
  return {
    account: 'markinit-confirmed-free-groq',
    key_sha256: createHash('sha256').update(key).digest('hex'),
    account_limits: policy.account_limits, model_limits,
  }
}

async function main() {
  await rm(output, { force: true })
  await rm(vocabularyPath, { force: true })
  try {
    const result = await profile(process.env)
    if (!result) return
    await writeFile(output, JSON.stringify(result), { mode: 0o600 })
    console.log('Groq Free catalog admitted:', JSON.stringify(Object.keys(result.model_limits)))
    try {
      await stageTokenizer()
    } catch {
      console.error('Model tokenizer unavailable; using conservative byte estimates.')
    }
  } catch {
    // A failed optional fallback must not prevent the working Gemini deployment.
    console.error('Groq Free admission unavailable; Gemini remains configured.')
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main()
