import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { after, test } from "node:test"
import { fileURLToPath, pathToFileURL } from "node:url"

const root = fileURLToPath(new URL("../", import.meta.url))
const upstream = path.join(root, ".cache/upstream/magpie-plugin/packages/mistral-vibe")
const plugin = path.join(root, ".cache/patched/magpie-plugin/packages/mistral-vibe")
const { Bridge } = await import(pathToFileURL(path.join(plugin, "relay.mjs")))
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "vibe-system-bridge-"))
const metaKey = "vibe-system-bridge"

// Reuse the pinned upstream's mock ACP + MCP implementation. Advertise our
// extension only in the patched-fixture mode. No live Vibe is started here.
const original = fs.readFileSync(path.join(upstream, "test/fake-vibe-acp.mjs"), "utf8")
const anchor = "        protocolVersion: 1,\n"
assert.equal(original.split(anchor).length, 2)
const fixture = path.join(scratch, "fake-vibe-acp.mjs")
fs.writeFileSync(fixture, original.replace(anchor, anchor + '        ...(process.env.VIBE_BRIDGE_TEST_SUPPORT === "yes" ? { _meta: { "vibe-system-bridge": { version: 1, systemPrompt: "override" } } } : {}),\n'))

after(() => fs.rmSync(scratch, { recursive: true, force: true, maxRetries: 8, retryDelay: 100 }))

function createBridge(context, support = true) {
  const folder = fs.mkdtempSync(path.join(scratch, "case-"))
  const log = path.join(folder, "acp.jsonl")
  const bridge = new Bridge({
    findAcp: () => fixture,
    vibeHome: path.join(folder, "home"),
    toolWaitMs: 5000,
    extraEnv: {
      VIBE_BRIDGE_TEST_SUPPORT: support ? "yes" : "no",
      VIBE_BRIDGE_STUB_LOG: log,
    },
  })
  context.after(() => bridge.close())
  const entries = () => fs.readFileSync(log, "utf8").trim().split("\n").map(line => JSON.parse(line))
  const requests = method => entries().filter(row => row.kind === "in" && row.method === method)
  return { bridge, entries, requests }
}

function request(system, content = "SAY ready") {
  return {
    model: "mistral-medium-3.5",
    system,
    messages: [{ role: "user", content }],
    stream: false,
  }
}

function send(bridge, body, scope = "client") {
  return bridge.handle(body, { apiKey: "offline-test-key", scope })
}

test("the exact host system crosses session metadata and stays out of user content", async context => {
  const { bridge, requests } = createBridge(context)
  const system = "Host persona\nUnicode \u7231\u4e3d\u4e1d\n"
  const response = await send(bridge, request(system))
  assert.equal(response.status, 200)
  const result = await response.json()
  assert.equal(result.content.find(block => block.type === "text").text, "ready")
  const creation = requests("session/new")[0].params
  assert.deepEqual(creation._meta[metaKey], { version: 1, systemPrompt: system })
  const prompt = requests("session/prompt")[0].params.prompt
  assert.equal(prompt.some(block => block.text?.includes(system)), false)
  assert.equal(prompt.some(block => block.text?.includes("<instructions>")), false)
})

test("system text blocks are joined without promoting user messages", async context => {
  const { bridge, requests } = createBridge(context)
  const body = request([{ type: "text", text: "First role" }, { type: "text", text: "Second rule" }], "SAY user-only-instruction")
  const response = await send(bridge, body)
  await response.json()
  assert.equal(requests("session/new")[0].params._meta[metaKey].systemPrompt, "First role\n\nSecond rule")
  assert.equal(requests("session/prompt")[0].params.prompt[0].text, "SAY user-only-instruction")
})

test("streamed replies preserve their message and text events", async context => {
  const { bridge, requests } = createBridge(context)
  const body = { ...request("Host streaming role", "SAY streamed-result"), stream: true }
  const response = await send(bridge, body)
  assert.equal(response.status, 200)
  const events = (await response.text()).split("\n\n")
    .map(block => block.split("\n").find(line => line.startsWith("data: ")))
    .filter(Boolean)
    .map(line => JSON.parse(line.slice(6)))
  const text = events.filter(event => event.type === "content_block_delta" && event.delta.type === "text_delta")
    .map(event => event.delta.text).join("")
  assert.equal(text, "streamed-result")
  assert.ok(events.some(event => event.type === "message_stop"))
  assert.equal(requests("session/new")[0].params._meta[metaKey].systemPrompt, "Host streaming role")
})

test("an unpatched ACP peer rejects a system request before session creation", async context => {
  const { bridge, requests } = createBridge(context, false)
  const response = await send(bridge, request("Private host instruction"))
  assert.equal(response.status, 503)
  const body = await response.json()
  assert.equal(JSON.stringify(body).includes("Private host instruction"), false)
  assert.equal(requests("session/new").length, 0)
  assert.equal(requests("session/prompt").length, 0)
})

test("a caller with no system can still use an unpatched ACP peer", async context => {
  const { bridge, requests } = createBridge(context, false)
  const response = await send(bridge, request(undefined))
  assert.equal(response.status, 200)
  await response.json()
  assert.equal(requests("session/new")[0].params._meta, undefined)
})

test("changing a system prompt opens a new session, and separate clients stay isolated", async context => {
  const { bridge, requests } = createBridge(context)
  const responses = await Promise.all([
    send(bridge, request("Client A role"), "a"),
    send(bridge, request("Client B role"), "b"),
  ])
  await Promise.all(responses.map(response => response.json()))
  const changed = await send(bridge, request("Client A updated role"), "a")
  await changed.json()
  const creations = requests("session/new")
  assert.equal(creations.length, 3)
  assert.deepEqual(creations.map(row => row.params._meta[metaKey].systemPrompt).sort(), ["Client A role", "Client A updated role", "Client B role"].sort())
})

test("a follow-up uses the existing session without repeating the system in user content", async context => {
  const { bridge, requests } = createBridge(context)
  const body = request("Host role")
  const first = await (await send(bridge, body)).json()
  body.messages.push({ role: "assistant", content: first.content }, { role: "user", content: "SAY second" })
  const second = await (await send(bridge, body)).json()
  assert.equal(second.content.find(block => block.type === "text").text, "second")
  assert.equal(requests("session/new").length, 1)
  assert.equal(requests("session/prompt")[1].params.prompt[0].text, "SAY second")
})

test("client tools and returned results complete their ACP and MCP round trip", async context => {
  const { bridge } = createBridge(context)
  const body = request("Use the host tools.", 'TOOL echo {"text":"hello"}')
  body.tools = [{ name: "echo", description: "Offline echo probe", input_schema: { type: "object", properties: { text: { type: "string" } } } }]
  const first = await (await send(bridge, body)).json()
  const call = first.content.find(block => block.type === "tool_use")
  assert.ok(call)
  assert.equal(call.name, "echo")
  assert.deepEqual(call.input, { text: "hello" })
  body.messages.push(
    { role: "assistant", content: first.content },
    { role: "user", content: [{ type: "tool_result", tool_use_id: call.id, content: "client-executed-result" }] },
  )
  const second = await (await send(bridge, body)).json()
  assert.equal(second.content.find(block => block.type === "text").text, "RESULT: client-executed-result")
})

test("different client tool inventories receive different MCP descriptor-cache identities", async context => {
  const { bridge, entries } = createBridge(context)
  const bodies = ["tool_a", "tool_b"].map(name => ({
    ...request("Common host role"),
    tools: [{ name, input_schema: { type: "object" } }],
  }))
  for (let index = 0; index < bodies.length; index++) {
    await (await send(bridge, bodies[index], `cache-client-${index}`)).json()
  }
  const servers = entries().filter(row => row.kind === "start")
    .map(row => JSON.parse(row.env.VIBE_MCP_SERVERS)[0])
  assert.equal(servers.length, 2)
  assert.equal(servers[0].name, "host")
  assert.equal(servers[1].name, "host")
  assert.match(servers[0].prompt, /^Host tool inventory [a-f0-9]{64}$/)
  assert.notEqual(servers[0].prompt, servers[1].prompt)
})
