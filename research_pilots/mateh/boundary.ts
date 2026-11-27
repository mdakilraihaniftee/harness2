// Opt-in research recorder. No change to the object returned to the agent.
import { createHash } from "node:crypto"
import { writeFileSync, readdirSync, readFileSync, lstatSync } from "node:fs"
import { join, relative } from "node:path"

function artifactSnapshot() {
  const root = process.env.MATEH_ARTIFACT_DIR
  if (!root) return null
  const hashes: Record<string, string> = {}
  let bytes = 0
  function visit(dir: string) {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name)
      const stat = lstatSync(path)
      if (stat.isSymbolicLink()) throw new Error("symlink in artifact snapshot")
      if (stat.isDirectory()) visit(path)
      if (stat.isFile()) {
        bytes += stat.size
        if (bytes > 128 * 1024 * 1024) throw new Error("artifact snapshot exceeds 128MiB")
        hashes[relative(root!, path)] = createHash("sha256").update(readFileSync(path)).digest("hex")
      }
    }
  }
  try { visit(root); return { status: "CAPTURED", files: hashes } }
  catch { return { status: "UNAVAILABLE", files: null } }
}

export function matehBoundary(input: any, output: any, phase: "raw" | "visible") {
  const root = process.env.MATEH_BOUNDARY_DIR
  if (!root) return
  try {
  const content = JSON.stringify(output ?? null)
  const contentHash = createHash("sha256").update(content).digest("hex")
  const key = createHash("sha256").update(JSON.stringify([input.sessionID, input.callID])).digest("hex")
  const event = { ...input, phase, contentHash, contentJSON: content, content: JSON.parse(content),
    timestamp: Date.now(), artifactSnapshot: artifactSnapshot() }
  // The host records missing provenance; recording must never change the tool response.
  writeFileSync(`${root}/${key}.${phase}.json`, JSON.stringify(event), { mode: 0o600, flag: "wx" })
  } catch (error: any) {
    console.error(`MATEH_RECORDING_ERROR phase=${phase} code=${error?.code ?? "SERIALIZATION"}`)
  }
}
