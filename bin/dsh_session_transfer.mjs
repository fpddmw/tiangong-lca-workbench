// Copy one exact terminal Session into a separate native store using its
// persistence provider. The original is opened read-only and kept in place.
import { createHash } from 'node:crypto'
import { realpathSync } from 'node:fs'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'
import { isDeepStrictEqual } from 'node:util'
import { turnObservation } from './dsh_native.mjs'

export async function transfer(binary, sourceRoot, targetRoot, id, turn, oldCwd, newCwd) {
  if (sourceRoot === targetRoot || oldCwd === newCwd) throw new Error('Use separate native stores and working directories.')
  const require = createRequire(realpathSync(binary))
  const get = name => import(pathToFileURL(require.resolve('@deepseek-ai/' + name)))
  const { Context } = await get('cordis')
  const { default: SessionStore } = await get('dsh-session')
  const provider = await get('dsh-session-persistence-jsonl')
  const source = new Context(), target = new Context()
  const plugins = [source.plugin(SessionStore), source.plugin(provider, { root: sourceRoot }),
    target.plugin(SessionStore), target.plugin(provider, { root: targetRoot })]
  try {
    await Promise.all(plugins.map(plugin => plugin.await()))
    const original = await source.sessionPersistence.open(id, 'read')
    try {
      const header = original.header
      const { events } = await original.read(0)
      const observed = turnObservation(events, Number(turn))
      if (header.id !== id || header.cwd !== oldCwd || header.origin === 'subagent' || header.agentPreset ||
          events.some(event => event.type === 'agent-preset/selected') ||
          observed.latest_turn !== Number(turn) || observed.terminal !== 'completed' ||
          observed.unreturned_tool_calls.length !== 0)
        throw new Error('The original header or exact terminal turn cannot be transferred.')
      const expected = { ...header, cwd: newCwd }
      const output = await target.sessionPersistence.create(expected, { inheritedEventCount: original.inheritedEventCount })
      try {
        await output.append(events)
        await output.flush()
      } finally {
        await output.close()
      }
      const retained = await target.sessionPersistence.open(id, 'read')
      try {
        const copy = (await retained.read(0)).events
        if (!isDeepStrictEqual(retained.header, expected) || !isDeepStrictEqual(copy, events) ||
            retained.inheritedEventCount !== original.inheritedEventCount)
          throw new Error('Native readback differs from the original session.')
        return { session_id: id, latest_turn: observed.latest_turn, terminal: observed.terminal,
          source_cwd: oldCwd, target_cwd: newCwd, artifact_path: await target.sessionPersistence.resolveCurrentLog(id),
          event_count: events.length, events_sha256: createHash('sha256').update(JSON.stringify(events)).digest('hex') }
      } finally {
        await retained.close()
      }
    } finally {
      await original.close()
    }
  } finally {
    for (const plugin of plugins.reverse()) await plugin.dispose()
  }
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    console.log(JSON.stringify(await transfer(...process.argv.slice(2))))
  } catch (error) {
    console.error(error.message)
    process.exitCode = 1
  }
}
