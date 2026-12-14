// Node resolve hook for the UI tests: maps the three specifiers a Hermes disk plugin may import to a test SDK stub
// and the host Desktop's own React (apps/desktop/node_modules), so plugin.js runs unmodified.
import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'

const NM = process.env.RC_DESKTOP_NODE_MODULES
const HERE = path.dirname(fileURLToPath(import.meta.url))
const MAP = {
  '@hermes/plugin-sdk': pathToFileURL(path.join(HERE, 'sdk-stub.mjs')).href,
  react: pathToFileURL(path.join(NM, 'react', 'index.js')).href,
  'react/jsx-runtime': pathToFileURL(path.join(NM, 'react', 'jsx-runtime.js')).href,
  'react-dom/client': pathToFileURL(path.join(NM, 'react-dom', 'client.js')).href,
  jsdom: pathToFileURL(path.join(NM, 'jsdom', 'lib', 'api.js')).href
}

export async function resolve(specifier, context, next) {
  if (MAP[specifier]) return { url: MAP[specifier], shortCircuit: true }
  return next(specifier, context)
}
