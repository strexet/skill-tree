'use strict';

const {spawn} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pipeline} = require('node:stream/promises');
const {run} = require('node:test');

const longFiles = [
  'test-director-project-setup.js',
  'test-director-installation.js',
  'test-director-workspace-migration.js',
  'test-plugin-installer.js',
  'test-director-first-install.js',
  'test-installation-integrity.js',
  'test-workspace-installation.js',
  'test-pr-workspace-installation.js',
  'test-decision-governance-installation.js',
];

function discover(directory) {
  const names = fs.readdirSync(directory, {withFileTypes: true})
    .filter(entry => /^test-.*\.js$/.test(entry.name))
    .filter(entry => entry.isFile() || (entry.isSymbolicLink() && fs.statSync(path.join(directory, entry.name)).isFile()))
    .map(entry => entry.name).sort();
  const prioritized = new Set(longFiles);
  return [...longFiles.filter(name => names.includes(name)),
    ...names.filter(name => !prioritized.has(name))].map(name => path.join(directory, name));
}

function workerCount(override) {
  if (override === undefined) {
    const capacity = os.availableParallelism?.() ?? os.cpus().length;
    return Math.max(1, Math.min(4, capacity - 1));
  }
  if (!/^[1-9]\d*$/.test(override) || !Number.isSafeInteger(Number(override))) {
    throw Error('SKILL_TREE_NODE_TEST_CONCURRENCY must be a positive integer');
  }
  return Number(override);
}

async function main() {
  process.env.PYTHONDONTWRITEBYTECODE = '1';
  const directory = fs.realpathSync(path.resolve(__dirname, '../tests'));
  const files = discover(directory);
  if (!files.length) throw Error('No Node test files were discovered');
  const concurrency = Math.min(files.length, workerCount(process.env.SKILL_TREE_NODE_TEST_CONCURRENCY));

  const controller = new AbortController();
  const interrupt = () => {
    process.exitCode = 1;
    controller.abort();
  };
  process.once('SIGINT', interrupt);
  process.once('SIGTERM', interrupt);
  const caseDurations = new Map();
  const fileDurations = new Map();
  try {
    // Older programmatic runners can retain a child after abort. The native
    // CLI already handles cancellation on those releases.
    const [major, minor] = process.versions.node.split('.').map(Number);
    if (major < 22) {
      const hasConcurrencyFlag = major >= 21 ||
        (major === 20 && minor >= 1) || (major === 18 && minor >= 19);
      const flags = hasConcurrencyFlag ? [`--test-concurrency=${concurrency}`] : [];
      const status = await new Promise((resolve, reject) => {
        const child = spawn(process.execPath, ['--test', ...flags, ...files], {
          signal: controller.signal, stdio: 'inherit',
        });
        child.once('error', error => {
          if (error.name !== 'AbortError') reject(error);
        });
        child.once('close', resolve);
      });
      process.exitCode = status || process.exitCode || (status === null ? 1 : 0);
      return;
    }

    const {tap} = require('node:test/reporters');
    const stream = run({files, concurrency, signal: controller.signal});
    const observeCase = ({file, nesting, details}) => {
      if (file && nesting === 0 && Number.isFinite(details?.duration_ms)) {
        caseDurations.set(file, (caseDurations.get(file) ?? 0) + details.duration_ms);
      }
    };
    stream.on('test:pass', observeCase);
    stream.on('test:fail', data => {
      observeCase(data);
      if (!data.todo && !data.skip) process.exitCode = 1;
    });
    stream.on('test:summary', ({file, duration_ms: duration}) => {
      if (file && Number.isFinite(duration)) fileDurations.set(file, duration);
    });
    await pipeline(stream, tap, process.stdout);
  } finally {
    process.removeListener('SIGINT', interrupt);
    process.removeListener('SIGTERM', interrupt);
  }

  const measured = fileDurations.size ? fileDurations : caseDurations;
  const slowest = [...measured.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
  for (const [file, duration] of slowest) {
    console.error(`Node test time: ${path.basename(file)} ${(duration / 1000).toFixed(2)}s`);
  }
}

if (require.main === module) {
  main().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
