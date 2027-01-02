const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const { runFixture } = require("./fixture-process.js");
const agents = require("../src/claude/role-agents.js");

const root = path.resolve(__dirname, "..");
const cli = path.join(root, "bin", "install.js");
const SKILL = "skill-tree-process-future-pending";
const ROLES = ["reviewer", "critic", "resolver", "final-reviewer", "arbiter", "planner", "worker", "controller"];
const READ_ONLY = ["reviewer", "critic", "resolver", "final-reviewer", "arbiter", "planner"];

function tmpdir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "skill-tree-role-agents-"));
}
function run(args) {
  return runFixture(process.execPath, [cli, "--flavor", "general", ...args], { cwd: root, encoding: "utf8" });
}
function install(target, providers = ["claude-code"], extra = []) {
  return run([...providers.flatMap(id => ["--only", id]), "--project", "--target", target, "--copy", "--skills", SKILL, ...extra]);
}
function agentFile(target, role) {
  return path.join(target, ".claude", "agents", "skill-tree-" + role + ".md");
}
function frontmatter(text) {
  const block = /^---\n([\s\S]*?)\n---\n/.exec(text);
  assert.ok(block, "role agent starts with YAML frontmatter");
  return Object.fromEntries(block[1].split("\n").map(line => [line.slice(0, line.indexOf(":")), line.slice(line.indexOf(":") + 1).trim()]));
}
function receipt(target) {
  return JSON.parse(fs.readFileSync(path.join(target, ".skill-tree", "installation", "profile.json"), "utf8"));
}
function withTarget(action) {
  const target = tmpdir();
  try { action(target); } finally { fs.rmSync(target, { recursive: true, force: true }); }
}

test("a claude-code installation writes owned role agents with allowlists and current defaults", () => withTarget(target => {
  const result = install(target);
  assert.equal(result.status, 0, result.stderr);
  const owned = receipt(target).agents;
  assert.deepEqual(Object.keys(owned).sort(), ROLES.map(role => ".claude/agents/skill-tree-" + role + ".md").sort());
  for (const role of ROLES) {
    const text = fs.readFileSync(agentFile(target, role), "utf8");
    assert.equal(text, agents.render(role));
    assert.ok(text.includes(agents.MARKER), role + " carries the owner marker");
    const fields = frontmatter(text);
    assert.equal(fields.name, "skill-tree-" + role);
    assert.equal(fields.model, "claude-opus-5-5");
    assert.equal(fields.effort, "high");
    assert.equal(owned[".claude/agents/skill-tree-" + role + ".md"].provider, "claude-code");
    if (READ_ONLY.includes(role)) {
      assert.equal(fields.tools, "Read, Grep, Glob, Bash");
      assert.equal(fields.disallowedTools, undefined);
    } else {
      assert.equal(fields.tools, undefined, role + " inherits editing tools, Skill, ToolSearch and Agent");
      const blocked = fields.disallowedTools.split(", ");
      for (const server of ["Claude_Browser", "ccd_session", "ccd_turn", "terminal", "visualize"])
        assert.ok(blocked.includes("mcp__" + server + "__*"), role + " blocks " + server);
      assert.ok(blocked.every(entry => /^mcp__[A-Za-z_]+__\*$/.test(entry)), "only app server wildcards are blocked");
    }
  }
  assert.equal(agents.ROLES.worker.profile, "implementer");
  for (const role of ["planner", "final-reviewer", "arbiter"]) assert.ok(agents.PROTECTED.has(role));
  assert.doesNotMatch(Object.values(agents.ROLES).map(spec => JSON.stringify(spec)).join("\n") + agents.MODEL, /sonnet|haiku/i);
  const verified = run(["--verify", "--only", "claude-code", "--project", "--target", target, "--skills", SKILL]);
  assert.equal(verified.status, 0, verified.stderr);
}));

test("verify reports a modified or missing owned role agent", () => withTarget(target => {
  assert.equal(install(target).status, 0);
  const file = agentFile(target, "critic"), original = fs.readFileSync(file, "utf8");
  const verify = () => run(["--verify", "--only", "claude-code", "--project", "--target", target, "--skills", SKILL]);
  fs.writeFileSync(file, original.replace("effort: high", "effort: low"));
  let result = verify();
  assert.notEqual(result.status, 0);
  assert.match(result.stdout + result.stderr, /Modified or missing owned role agent: \.claude\/agents\/skill-tree-critic\.md/);
  fs.rmSync(file);
  result = verify();
  assert.notEqual(result.status, 0);
  assert.match(result.stdout + result.stderr, /Modified or missing owned role agent/);
  fs.writeFileSync(file, original);
  result = verify();
  assert.equal(result.status, 0, result.stderr);
}));

function sourceCopy() {
  const copy = tmpdir(), source = path.join(copy, ".skill-tree");
  for (const dir of ["common", "domains", "templates", "config", "lib", "src", "bin", "tests/fixtures/director"])
    if (fs.existsSync(path.join(root, dir))) fs.cpSync(path.join(root, dir), path.join(source, dir), { recursive: true });
  return { copy, source };
}
function editCatalog(source, edit) {
  const file = path.join(source, "config", "claude-models.json");
  const catalog = JSON.parse(fs.readFileSync(file, "utf8"));
  edit(catalog);
  fs.writeFileSync(file, JSON.stringify(catalog, null, 2) + "\n");
}
function previousGeneration() {
  // An earlier source generation with one retired role and older agent bytes.
  const { copy, source } = sourceCopy();
  const module = path.join(source, "src", "claude", "role-agents.js");
  fs.appendFileSync(module, `
const currentFiles=module.exports.files;
module.exports.files=dir=>{const out=currentFiles(dir);for(const item of Object.values(out))item.content+="<!-- previous generation -->\\n";
 out[path.posix.join(dir,"skill-tree-retired.md")]={role:"retired",content:"retired\\n"};return out;};
`);
  return copy;
}

test("update rewrites owned agents and removes agents the generation no longer owns", () => withTarget(target => {
  const copy = previousGeneration();
  let old;
  try {
    old = run(["--source", copy, "--only", "claude-code", "--project", "--target", target, "--copy", "--skills", SKILL]);
  } finally { fs.rmSync(copy, { recursive: true, force: true }); }
  assert.equal(old.status, 0, old.stdout + old.stderr);
  assert.ok(fs.existsSync(agentFile(target, "retired")));
  assert.match(fs.readFileSync(agentFile(target, "worker"), "utf8"), /previous generation/);
  const updated = install(target);
  assert.equal(updated.status, 0, updated.stderr);
  assert.equal(fs.existsSync(agentFile(target, "retired")), false);
  for (const role of ROLES) assert.equal(fs.readFileSync(agentFile(target, role), "utf8"), agents.render(role));
  assert.equal(Object.keys(receipt(target).agents).length, ROLES.length);
  const verified = run(["--verify", "--only", "claude-code", "--project", "--target", target, "--skills", SKILL]);
  assert.equal(verified.status, 0, verified.stderr);
}));

test("installation refuses to overwrite a user-owned agent with the same name", () => withTarget(target => {
  const file = agentFile(target, "reviewer"), mine = "---\nname: skill-tree-reviewer\n---\nmine\n";
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, mine);
  const result = install(target);
  assert.notEqual(result.status, 0);
  assert.match(result.stdout + result.stderr, /Unowned role agent conflict: \.claude\/agents\/skill-tree-reviewer\.md/);
  assert.equal(fs.readFileSync(file, "utf8"), mine);
  assert.equal(fs.existsSync(agentFile(target, "critic")), false);
}));

test("installations without claude-code receive no agents and uninstall removes them", () => withTarget(target => {
  let result = install(target, ["codex"]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(fs.existsSync(path.join(target, ".claude", "agents")), false);
  assert.equal(receipt(target).agents, undefined);
  result = install(target, ["claude-code"]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(Object.keys(receipt(target).agents).length, ROLES.length);
  result = run(["--uninstall", "--only", "claude-code", "--project", "--target", target, "--skills", SKILL]);
  assert.equal(result.status, 0, result.stderr);
  for (const role of ROLES) assert.equal(fs.existsSync(agentFile(target, role)), false);
  assert.equal(receipt(target).agents, undefined);
  result = run(["--verify", "--only", "codex", "--project", "--target", target, "--skills", SKILL]);
  assert.equal(result.status, 0, result.stderr);
}));

test("shared references direct Claude Code role launches through installed agents", () => {
  const governance = fs.readFileSync(path.join(root, "common", "references", "decision-governance.md"), "utf8");
  const review = fs.readFileSync(path.join(root, "common", "references", "pr-review-cycle.md"), "utf8");
  for (const text of [governance, review]) {
    assert.match(text, /In Claude Code, launch [^\n]*Agent tool with `subagent_type` set to `skill-tree-/);
    assert.match(text, /Other hosts keep the host-specific/);
  }
  assert.match(governance, /`skill-tree-resolver`, `skill-tree-critic` or `skill-tree-arbiter`/);
  assert.match(review, /`skill-tree-reviewer`[^\n]*`skill-tree-final-reviewer`/);
  assert.match(governance, /The host supplies a separate resolver context for Auto decisions\./);
});

test("the model catalog supplies every role model and effort", () => {
  const catalog = JSON.parse(fs.readFileSync(path.join(root, "config", "claude-models.json"), "utf8"));
  assert.deepEqual(catalog.default, { model: "claude-opus-5-5", effort: "high" });
  assert.equal(catalog.models.find(item => item.id === catalog.default.model).protected_roles, true);
  assert.deepEqual({ model: agents.MODEL, effort: agents.EFFORT }, catalog.default);
  assert.doesNotMatch(fs.readFileSync(path.join(root, "src", "claude", "role-agents.js"), "utf8"), /claude-(opus|sonnet|haiku|fable)/);
});

test("an owner choice renders any catalog model and effort for protected roles", () => {
  const catalog = JSON.parse(fs.readFileSync(path.join(root, "config", "claude-models.json"), "utf8"));
  const weak = catalog.models.find(item => item.protected_roles !== true);
  assert.ok(weak, "the catalog lists a model without protected_roles");
  for (const role of agents.PROTECTED) {
    for (const value of [{ model: weak.id, effort: "high" }, { model: agents.MODEL, effort: catalog.efforts[0] }]) {
      assert.deepEqual(agents.normalize({ [role]: value }), { [role]: value });
      const text = agents.render(role, { [role]: value });
      assert.match(text, new RegExp("\\nmodel: " + value.model + "\\neffort: " + value.effort + "\\n"));
    }
  }
  assert.throws(() => agents.normalize({ planner: { model: "claude-unknown-0-0", effort: "high" } }), /Unknown Claude role model or effort for planner/);
  assert.throws(() => agents.normalize({ arbiter: { model: agents.MODEL, effort: "extreme" } }), /Unknown Claude role model or effort for arbiter/);
});

test("a renamed model family in the catalog reaches owned agents through update", () => withTarget(target => {
  assert.equal(install(target).status, 0);
  const { copy, source } = sourceCopy();
  let result;
  try {
    editCatalog(source, catalog => {
      catalog.models.push({ id: "claude-aurora-6-0", family: "aurora", protected_roles: true });
      catalog.default = { model: "claude-aurora-6-0", effort: "xhigh" };
    });
    result = run(["--source", copy, "--only", "claude-code", "--project", "--target", target, "--copy", "--skills", SKILL]);
  } finally { fs.rmSync(copy, { recursive: true, force: true }); }
  assert.equal(result.status, 0, result.stdout + result.stderr);
  for (const role of ROLES) {
    const fields = frontmatter(fs.readFileSync(agentFile(target, role), "utf8"));
    assert.equal(fields.model, "claude-aurora-6-0");
    assert.equal(fields.effort, "xhigh");
  }
  const verified = run(["--verify", "--only", "claude-code", "--project", "--target", target, "--skills", SKILL]);
  assert.equal(verified.status, 0, verified.stdout + verified.stderr);
}));

test("an inconsistent model catalog stops installation with an explicit error", () => withTarget(target => {
  for (const edit of [
    catalog => { catalog.default.model = "claude-retired-4-0"; },
    catalog => { catalog.default.effort = "turbo"; },
    catalog => { catalog.models.find(item => item.id === catalog.default.model).protected_roles = false; },
  ]) {
    const { copy, source } = sourceCopy();
    let result;
    try {
      editCatalog(source, edit);
      result = run(["--source", copy, "--only", "claude-code", "--project", "--target", target, "--copy", "--skills", SKILL]);
    } finally { fs.rmSync(copy, { recursive: true, force: true }); }
    assert.notEqual(result.status, 0);
    assert.match(result.stdout + result.stderr, /Unknown Claude role model/);
    assert.equal(fs.existsSync(path.join(target, ".claude", "agents")), false);
  }
}));

test("a run worktree from a tracked older agent generation adopts the current role agents", t => {
  const { spawnSync } = require("node:child_process");
  const base = fs.realpathSync(tmpdir());
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const repo = path.join(base, "queue"), target = path.join(base, "worktree"), remote = path.join(base, "remote.git");
  const exec = (command, args, options = {}) => {
    const result = spawnSync(command, args, { encoding: "utf8", timeout: 120000, ...options });
    assert.equal(result.status, 0, result.stdout + result.stderr);
    return result.stdout;
  };
  const git = (checkout, ...args) => exec("git", ["-C", checkout, ...args]);
  const put = (rel, text) => { fs.mkdirSync(path.dirname(path.join(repo, rel)), { recursive: true }); fs.writeFileSync(path.join(repo, rel), text); };
  fs.mkdirSync(repo);
  git(repo, "init", "-b", "develop");
  git(repo, "config", "user.name", "Fixture"); git(repo, "config", "user.email", "fixture@example.invalid");
  git(repo, "config", "commit.gpgsign", "false");
  put("source.py", "value = 1\n");
  put(".skill-tree/documents/future.md", "# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n");
  const skill = "skill-tree-work-through-next", pkg = ".claude/skills/" + skill;
  const copy = previousGeneration();
  try {
    const old = run(["--source", copy, "--target", repo, "--only", "claude-code", "--skills", skill, "--with-init"]);
    assert.equal(old.status, 0, old.stdout + old.stderr);
  } finally { fs.rmSync(copy, { recursive: true, force: true }); }
  assert.ok(fs.existsSync(agentFile(repo, "retired")));
  git(repo, "add", "--force", "--", pkg, ".claude/agents", ".skill-tree/installation", "CLAUDE.md", "source.py", ".skill-tree/documents/future.md");
  const transient = git(repo, "ls-files", ".skill-tree/installation").split("\n").filter(rel => rel.startsWith(".skill-tree/installation/."));
  if (transient.length) git(repo, "rm", "--cached", "--", ...transient);
  git(repo, "commit", "-m", "Track the older owned installation");
  exec("git", ["init", "--bare", remote]);
  git(repo, "remote", "add", "origin", remote); git(repo, "push", "origin", "develop");
  // The canonical checkout updates to the current generation without committing the update.
  const updated = run(["--target", repo, "--only", "claude-code", "--skills", skill, "--with-init"]);
  assert.equal(updated.status, 0, updated.stdout + updated.stderr);
  assert.equal(fs.existsSync(agentFile(repo, "retired")), false);

  const helper = path.join(repo, pkg, "scripts/workflow-state.py");
  let step = 0;
  const command = (name, input, options = []) => {
    const request = path.join(base, "request-" + step++ + ".json");
    fs.writeFileSync(request, JSON.stringify(input));
    return JSON.parse(exec("python3", ["-B", helper, name, repo, "--input", request, ...options]));
  };
  const pending = command("intake", { title: "Adopt current role agents", description: "Admit the run worktree.", expected_behavior: "Admit the run worktree." });
  const goal = "Admit the run worktree.";
  const check = { id: "behavior", recipe_id: "static-inspection", criteria: [goal], sources: ["source.py"], parameters: {}, assertion: goal, timing: "immediate" };
  const body = "Goal:\n- " + goal + "\n\nTouch:\n- source.py\n\nValidation:\n```json\n" + JSON.stringify({ checks: [check] }) + "\n```\n\nAcceptance:\n- " + goal + "\n";
  const [task] = command("process", { selectors: [pending.id], dispositions: { [pending.id]: { status: "promoted", reason: "The fixture admits one run worktree." } },
    tasks: [{ title: "Adopt current role agents", body, parent_pending_ids: [pending.id] }] }).created_ids;
  command("workspace-setup", {});
  const started = command("start", { worktree: target }, ["--id", task]);
  assert.ok(fs.existsSync(agentFile(target, "retired")), "the tracked baseline carries the older generation");
  const [program, ...args] = started.profile_handoff.argv;
  const settings = path.join(target, ".claude", "settings.local.json"), canonical = path.join(repo, ".claude", "settings.local.json");
  assert.equal(JSON.parse(git(target, "show", "HEAD:.skill-tree/installation/profile.json")).context_hooks["claude-code"].created, true);
  assert.ok(fs.existsSync(canonical), "the canonical checkout keeps its untracked compact settings");
  assert.equal(fs.existsSync(settings), false, "a new linked checkout omits the untracked settings");
  const refuse = (prepare, expected) => {
    prepare();
    const result = spawnSync(program, args, { encoding: "utf8", timeout: 120000 });
    assert.notEqual(result.status, 0, result.stdout);
    assert.match(JSON.parse(result.stdout).error, expected);
    assert.ok(fs.existsSync(agentFile(target, "retired")), "a refused admission leaves the tracked generation");
  };
  const edited = '{"private":true}\n';
  refuse(() => fs.writeFileSync(settings, edited), /Unowned, missing, duplicate or edited compact hook/);
  assert.equal(fs.readFileSync(settings, "utf8"), edited);
  fs.unlinkSync(settings);
  refuse(() => fs.symlinkSync(canonical, settings), /Symlink input is unsupported|Unsafe project hook settings/);
  assert.ok(fs.lstatSync(settings).isSymbolicLink());
  fs.unlinkSync(settings);
  const admitted = JSON.parse(exec(program, args, { timeout: 120000 }));
  assert.equal(admitted.status, "admitted", JSON.stringify(admitted));
  assert.equal(fs.existsSync(settings), false, "admission verifies the reconstructed hook without writing settings");
  assert.equal(receipt(target).context_hooks, undefined);
  const profile = fs.readFileSync(path.join(target, ".skill-tree", "installation", "profile.json"));
  const again = JSON.parse(exec(program, args, { timeout: 120000 }));
  assert.deepEqual(again, admitted);
  assert.deepEqual(fs.readFileSync(path.join(target, ".skill-tree", "installation", "profile.json")), profile);
  assert.equal(fs.existsSync(agentFile(target, "retired")), false);
  for (const role of ROLES) assert.equal(fs.readFileSync(agentFile(target, role), "utf8"), agents.render(role));
  assert.deepEqual(receipt(target).agents, receipt(repo).agents);
});

test("only a fully installer-created compact hook with its reader proof can be reconstructed", () => withTarget(target => {
  const contexts = require("../lib/director-routing-bridge.js");
  const result = install(target);
  assert.equal(result.status, 0, result.stdout + result.stderr);
  const { context_hooks: hooks, bundle_digests: digests } = receipt(target);
  const settings = path.join(target, ".claude", "settings.local.json"), bytes = fs.readFileSync(settings);
  fs.unlinkSync(settings);
  const plan = (record, relocation) => contexts.contextPlan(target, { "claude-code": record }, ["claude-code"], [], undefined, digests,
    { verify: true, qualify: false, relocation });
  assert.throws(() => plan(hooks["claude-code"]), /compact hook/, "ordinary verification stays strict");
  const rebuilt = [];
  plan(hooks["claude-code"], rebuilt);
  assert.deepEqual(rebuilt.map(row => [row.relative, row.content]), [[".claude/settings.local.json", bytes]]);
  const { proof, ...unproven } = hooks["claude-code"];
  for (const record of [unproven, { ...hooks["claude-code"], proof: "0".repeat(64) }, { ...hooks["claude-code"], created: false },
                        { ...hooks["claude-code"], groups: false }, { ...hooks["claude-code"], extra: true }]) {
    const rows = [];
    assert.throws(() => plan(record, rows), /compact hook|compact reader proof/);
    assert.deepEqual(rows, []);
  }
  assert.equal(fs.existsSync(settings), false, "reconstruction never writes settings");
}));

test("one process can verify an installation and then apply a catalog update", () => withTarget(target => {
  const core = require("../lib/installation.js");
  const selections = [{ rel: ".claude/skills/" + SKILL, provider: "claude-code", name: SKILL }];
  core.install(target, root, "general", selections);
  core.verify(target, path.join(target, ".skill-tree", "installation", "source"));
  const { copy, source } = sourceCopy();
  try {
    editCatalog(source, catalog => {
      catalog.models.push({ id: "claude-aurora-6-0", family: "aurora", protected_roles: true });
      catalog.default = { model: "claude-aurora-6-0", effort: "xhigh" };
    });
    core.install(target, source, "general", selections);
  } finally { fs.rmSync(copy, { recursive: true, force: true }); }
  assert.equal(frontmatter(fs.readFileSync(agentFile(target, "critic"), "utf8")).model, "claude-aurora-6-0");
  core.verify(target, path.join(target, ".skill-tree", "installation", "source"));
}));
