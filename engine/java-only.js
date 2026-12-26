'use strict'
// Run immediately after npm ci in the dedicated MinePartner engine. This is
// optional. A normal npm ci restores the complete, unmodified distribution.
const fs = require('node:fs')
const path = require('node:path')
const base = fs.realpathSync(__dirname)
function localDirectory (parent, name) {
  const p = path.join(parent, name)
  const st = fs.lstatSync(p)
  if (!st.isDirectory() || st.isSymbolicLink() || fs.realpathSync(p) !== p) throw new Error('目录不是本地引擎的普通目录。')
  return p
}
function compact () {
  if (require('./package.json').name !== 'minepartner-engine') throw new Error('引擎目录错误')
  const root = localDirectory(localDirectory(base, 'node_modules'), 'minecraft-data')
  const version = require('./package-lock.json').packages['node_modules/minecraft-data'].version
  if (version !== '3.120.0' || require(path.join(root, 'package.json')).version !== version) return 0
  const data = ['minecraft-data', 'data', 'bedrock'].reduce(localDirectory, root)
  let bytes = 0
  for (const folder of fs.readdirSync(data)) {
    if (!/^1\.[0-9]+(?:\.[0-9]+)?$/.test(folder)) continue
    const dir = localDirectory(data, folder)
    // Leave metadata, the shared common/ registry and all Java resources intact.
    for (const name of fs.readdirSync(dir)) {
      if (!/^[a-zA-Z0-9_]+\.(json|yml)$/.test(name) || name === 'version.json') continue
      const file = path.join(dir, name)
      const stat = fs.lstatSync(file)
      if (!stat.isFile() || stat.isSymbolicLink() || fs.realpathSync(file) !== file) continue
      fs.unlinkSync(file)
      bytes += stat.size
    }
  }
  return bytes
}
if (require.main === module) {
  const bytes = compact()
  require('mineflayer')
  require('mineflayer-pathfinder')
  for (const v of ['1.20.1', '1.21.4', '26.1']) {
    if (!require('minecraft-data')(v)?.blocksByName?.stone) throw new Error('Java 版依赖不完整')
  }
  console.log('Java 版数据已就绪，节省 ' + (bytes / 1048576).toFixed(1) + ' MiB。')
}
