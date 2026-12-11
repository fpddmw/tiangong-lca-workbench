// Author tools: local checks, original login refresh, and independent review.
import {createRequire} from 'node:module'
import {realpathSync} from 'node:fs'
import {pathToFileURL} from 'node:url'

function nativeParameters(declaration) {
  const schema = declaration.inputSchema
  return Object.fromEntries(Object.entries(schema.properties).map(([name, value]) => {
    // The installed DSH value DSL lacks minItems. The common dispatcher still
    // validates the complete authoritative schema, including nonempty argv.
    const {minItems, ...nativeValue} = value
    return [name, {...nativeValue, ...(schema.required.includes(name) ? {required:true} : {})}]
  }))
}

export async function installTiangongCli(ctx, moduleEntry, channel, declaration) {
  const require = createRequire(realpathSync(moduleEntry))
  const {defineTool} = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-tools')))
  ctx.tools.register(defineTool({
    name:'tiangong_cli', description:declaration.description, parameters:nativeParameters(declaration),
    output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},
    async execute(args,exec) { return JSON.stringify(await channel.request('tiangong_cli',JSON.stringify(args),exec.signal)) },
    presentCall:()=>({card:'generic',title:'TianGong CLI',kind:'read'}),
  }))
}

export async function installLocalCheck(ctx, moduleEntry, channel) {
  const require = createRequire(realpathSync(moduleEntry))
  const {defineTool} = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-tools')))
  ctx.tools.register(defineTool({
    name:'local_check',
    description:'Run a local calculation or offline CLI check with network access denied by the OS. Reviewer candidates remain read-only. Save temporary reports under the HTAM_CHECK_OUTPUT environment directory; the result returns that path. This grants no database or credential access.',
    parameters:{argv:{type:'array',items:{type:'string'},required:true,description:'Executable followed by arguments; no implicit shell.'}},
    output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},
    async execute(args,exec) { return JSON.stringify(await channel.request('local_check',JSON.stringify(args),exec.signal)) },
    presentCall:()=>({card:'generic',title:'Offline calculation',kind:'read'}),
  }))
}
