'use strict';
const fs = require('node:fs');
const path = require('node:path');
function resolveDataDirectory({ root, userData, packaged, exeDir, portableDir, override }) {
  if (override) return path.resolve(override);
  if (!packaged) return path.join(root, 'backend', 'data');
  const legacy = path.join(portableDir || exeDir, 'data');
  try { if (fs.statSync(legacy).isDirectory()) return legacy; } catch {}
  return path.join(userData, 'backend-data');
}
module.exports = { resolveDataDirectory };
