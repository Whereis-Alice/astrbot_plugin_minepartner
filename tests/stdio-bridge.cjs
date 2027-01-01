'use strict'

// Exercise the connector's one-shot loopback listener and its stdio/child lifecycle.
// The injected process only echoes between stdio and the test Engine on 127.0.0.1.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { connect, validate, validateRoute, sshArgs } = require(process.argv[2])
const p = validate(require(require('node:path').join(process.argv[3], 'forge-pc.json')))
assert.equal(p.host, '127.0.0.1')
const route = validateRoute({ mode: 'ssh', host: 'example.invalid', port: 22, user: 'tester' })
assert.ok(!sshArgs(route, p.relay_port).some(s => s.startsWith('UserKnownHostsFile=')))
const knownHosts = require('node:path').join(process.argv[3], 'forge known hosts')
require('node:fs').writeFileSync(knownHosts, 'example.invalid ssh-ed25519 fixture')
const local = validateRoute({ ...route, knownHosts })
function localProcess (command, args, options) {
  assert.equal(command, 'ssh')
  assert.ok(args.includes('StrictHostKeyChecking=yes'))
  assert.ok(args.includes('BatchMode=yes'))
  assert.ok(args.includes('UserKnownHostsFile="' + knownHosts.split(require('node:path').sep).join('/') + '"'))
  assert.ok(args.includes('UpdateHostKeys=no'))
  assert.deepEqual(args.slice(-3), ['-W', '127.0.0.1:' + p.relay_port, 'tester@example.invalid'])
  return spawn(process.execPath, ['-e', [
    'const s = require("node:net").connect(Number(process.argv[1]), "127.0.0.1")',
    's.on("error", () => process.exit(1))',
    's.once("close", () => process.exit(0))',
    's.pipe(process.stdout)',
    'process.stdin.pipe(s)'
  ].join('\n'), String(p.relay_port)], options)
}
connect(p, local, () => {}, () => { process.exitCode = 1 }, localProcess)
