/* Runs on Vercel, where the existing credential is already available. */
import { createHash } from 'node:crypto'
import { rm, writeFile } from 'node:fs/promises'
import { pathToFileURL } from 'node:url'

const endpoint = 'https://generativelanguage.googleapis.com/v1beta'
const candidates = ['gemini-3.1-flash-lite', 'gemini-3.5-flash-lite', 'gemini-3.8-flash']
const output = 'backend/markinit/_verified_gemini_free.json'
const allowedQuota = quota => Array.isArray(quota) && quota.length === 3
  && quota.every(value => Number.isSafeInteger(value) && value > 0 && value <= 10_000_000)

async function request(fetcher, key, path, body) {
  const result = await fetcher(endpoint + path, {
    method: body ? 'POST' : 'GET',
    headers: { 'x-goog-api-key': key, ...(body && { 'content-type': 'application/json' }) },
    redirect: 'error',
    signal: AbortSignal.timeout(10_000),
    ...(body && { body: JSON.stringify(body) }),
  })
  if (!result.ok) return { status: result.status }
  const reader = result.body.getReader()
  const chunks = []
  let length = 0
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    length += value.byteLength
    if (length > 1_000_000) {
      await reader.cancel()
      throw new Error('Response too large')
    }
    chunks.push(value)
  }
  return { status: result.status, payload: JSON.parse(Buffer.concat(chunks).toString('utf8')) }
}

export async function discover(key, fetcher) {
  const available = new Set()
  let page = ''
  for (let count = 0; count < 4; count++) {
    const params = new URLSearchParams({ pageSize: '100' })
    if (page) params.set('pageToken', page)
    const { status, payload } = await request(fetcher, key, '/models?' + params)
    if (status !== 200 || !Array.isArray(payload?.models)) throw new Error('Model catalog unavailable')
    for (const entry of payload.models) {
      const id = typeof entry?.name === 'string' && entry.name.startsWith('models/') ? entry.name.slice(7) : ''
      if (candidates.includes(id) && entry.supportedGenerationMethods?.includes('generateContent')
          && Number.isInteger(entry.outputTokenLimit) && entry.outputTokenLimit >= 352) available.add(id)
    }
    page = payload.nextPageToken
    if (!page) return available
    if (typeof page !== 'string' || page.length > 512) throw new Error('Invalid catalog cursor')
  }
  throw new Error('Model catalog exceeds page budget')
}

export async function probe(key, id, fetcher) {
  if (!candidates.includes(id)) throw new Error('Model is outside the Free allowlist')
  const { status, payload } = await request(fetcher, key, '/models/' + id + ':generateContent', {
    contents: [{ role: 'user', parts: [{ text: 'Return the integer 2 in the result field.' }] }],
    generationConfig: {
      responseMimeType: 'application/json',
      responseJsonSchema: {
        type: 'object', properties: { result: { type: 'integer' } },
        required: ['result'], additionalProperties: false,
      },
      maxOutputTokens: 352,
      thinkingConfig: { thinkingLevel: id === 'gemini-3.8-flash' ? 'LOW' : 'MINIMAL' },
    },
  })
  const choice = payload?.candidates?.[0]
  let valid = false
  if (choice?.finishReason === 'STOP') {
    try {
      const visible = choice.content.parts.filter(item => !item.thought).map(item => item.text).join('')
      const answer = JSON.parse(visible)
      valid = answer?.result === 2 && Object.keys(answer).length === 1
    } catch {
      valid = false
    }
  }
  const usage = payload?.usageMetadata
  return {
    status, valid, input: Number.isInteger(usage?.promptTokenCount) ? usage.promptTokenCount : null,
    output: Number.isInteger(usage?.candidatesTokenCount) ? usage.candidatesTokenCount : null,
    reasoning: Number.isInteger(usage?.thoughtsTokenCount) ? usage.thoughtsTokenCount : null,
  }
}

async function main() {
  await rm(output, { force: true })
  if (process.env.MARKINIT_GEMINI_FREE_CONFIRMED !== '1') return
  const key = process.env.MARKINIT_GEMINI_API_KEY?.trim()
  if (!key) throw new Error('Existing Gemini deployment secret is absent')
  const policy = JSON.parse(process.env.MARKINIT_GEMINI_FREE_QUOTAS || '{}')
  if (!allowedQuota(policy.account_limits) || !policy.model_limits || Array.isArray(policy.model_limits)) {
    throw new Error('A verified Gemini quota profile is required')
  }
  const available = await discover(key, fetch)
  console.log('Gemini catalog eligible text models:', JSON.stringify([...available]))
  const ready = new Set((process.env.MARKINIT_GEMINI_FREE_READY_MODELS || '').split(',').map(name => name.trim()))
  const verify = process.env.MARKINIT_VERIFY_GEMINI_FREE === 'true'
  const selected = process.env.MARKINIT_VERIFY_GEMINI_MODEL || ''
  if (selected && !candidates.includes(selected)) throw new Error('Invalid probe selection')
  const admitted = {}
  const probeTargets = []
  for (const [id, limit] of Object.entries(policy.model_limits)) {
    if (!candidates.includes(id) || !allowedQuota(limit)) throw new Error('Invalid approved model quota')
    if (!available.has(id)) continue
    if (verify && (!selected || selected === id)) {
      probeTargets.push(id)
      continue
    }
    if (ready.has(id)) admitted[id] = limit
  }
  for (const id of probeTargets) {
    const evidence = await probe(key, id, fetch)
    console.log('Gemini structured probe:', JSON.stringify({ id, ...evidence }))
    if (evidence.valid) admitted[id] = policy.model_limits[id]
  }
  if (!Object.keys(admitted).length) throw new Error('No quota-approved Gemini model authenticated successfully')
  await writeFile(output, JSON.stringify({
    account: 'markinit-existing-free-gemini',
    key_sha256: createHash('sha256').update(key).digest('hex'),
    account_limits: policy.account_limits,
    model_limits: admitted,
  }), { mode: 0o600 })
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch(() => {
    // Avoid printing provider bodies, headers, credentials, or project identifiers.
    console.error('Gemini Free bootstrap failed. Live routing stays unavailable.')
    process.exitCode = 1
  })
}
