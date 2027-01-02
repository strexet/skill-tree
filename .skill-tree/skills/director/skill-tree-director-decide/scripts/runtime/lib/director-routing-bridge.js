"use strict";

const fs = require("node:fs");
const path = require("node:path");
const composer = require("./composer.js");

const BEGIN = "<!-- BEGIN skill-tree-director-routing -->";
const END = "<!-- END skill-tree-director-routing -->";
const priorWorkflowGuidance = [
  'For fresh managed implementation, preview Full Cycle through `project-route` with `"operation": "skill-tree-full-cycle"` before creating a branch or editing product files.',
  "For queue-only intake, use `intake`. For inspection, use `project-read`. For existing prioritized work, route the exact task or approved group through the requested implementation operation.",
  "Begin scoped source edits after Core admits the exact task and isolated worktree. Follow the owner's separate publication and merge authorization."
];
const messageRule = "In every update and reply, give a task title, descriptive run name or verified commit subject before any optional ID or hash. Keep labels within 72 characters and end shortened text with one `…`.";
const workflowGuidance = [...priorWorkflowGuidance, messageRule];
function setupEntry(host) {
  const folder = host.id === "generic" ? "." : host.projectPath;
  return path.posix.join(folder, "skill-tree-director-setup/scripts/director-entry.py");
}

function instructions(entry, introduction, status, guidance = []) {
  return [
    BEGIN,
    "For requests about a project in this workspace, use the Skill Tree Director first.",
    "Read `.skill-tree/.director/workspace.json` and invoke the installed Setup entry named in `setup_entry`. Run `project-route` before opening a product queue, reading project files, or choosing a child skill. Use `project-menu` to discover projects and available setup actions.",
    "Use `project-read` even for an ordinary README question. Read from the exact checkout returned by `project-route`. A failed route is a Director prerequisite to report before continuing the request.",
    introduction + " `" + entry + "`. For example, run `python3 -B " + entry + " project-menu .skill-tree/.director`.",
    "For example, run `printf '%s\\n' '{\"operation\":\"" + status + "\"}' | python3 -B " + entry + " project-route .skill-tree/.director --input /dev/stdin`. Use `project-read` for a general question, `discovery` for capabilities, and the exact operation or skill identifier otherwise.",
    "Omit `project_id` when the request names no project so the route can select the co-located project. If the route asks for a selection, use the exact intended project from the menu.",
    "Execute the returned `entry`, `command`, and `input` for status and audit. Use `status` for one project, `workspace-status` for all projects, and `audit` for workspace audit. Use an exact project ID to focus an audit. A run-specific audit or diagnosis takes an exact selector. Report actual child audit results.",
    "Treat an unlabeled request to add, process, or implement tasks as a Director request. Follow the authorized objective and exact assignment route. For grouped work report the exact selection and any blocked assignment.",
    "Use direct Core only when the owner explicitly requests it. Pass `route: \"direct\"` to preview that choice and use `--direct-project` for direct queue writes. The route preview grants no effect permissions.",
    ...guidance, END
  ].join("\n");
}

// Releases through 1.0.3 used this exact Codex text for every host.
const codexEntry = ".skill-tree/.director/.agents/skills/skill-tree-director-setup/scripts/director-entry.py";
const resolution = "Resolve `setup_entry` relative to `.skill-tree/.director`, the directory containing `workspace.json`. Use the resulting path from the workspace root.";
const guide = [...priorWorkflowGuidance, resolution, messageRule];
const codex = guidance => instructions(codexEntry, "In Codex, the Setup entry is normally", "status", guidance);
const historical = [codex(), codex(priorWorkflowGuidance), codex([...priorWorkflowGuidance, resolution]), codex(guide)];

// Hosts with role agents name them so routed project work reuses the installed Claude Code subagents.
function roleGuidance(host) {
  if (!host?.agentsPath) return [];
  const names = Object.keys(require("../src/claude/role-agents.js").ROLES).map(role => "`skill-tree-" + role + "`");
  return ["In Claude Code, launch Skill Tree roles through the Agent tool with `subagent_type` set to the matching role agent when the receiving project installs it: " +
    names.join(", ") + ". Read `.skill-tree/installation/source/src/claude/guide.md` in that project for role choices. A missing private role policy disables isolated Claude children."];
}

function blockFor(host) {
  if (!host) return null;
  const entry = path.posix.join(".skill-tree/.director", setupEntry(host));
  if (entry === codexEntry) return codex(guide);
  return instructions(entry, "The installed Setup entry for this host is", "workspace-status", [...guide, ...roleGuidance(host)]);
}

// Releases through 1.0.10 wrote the same block without role guidance.
function previousFor(host) {
  if (!host) return null;
  const entry = path.posix.join(".skill-tree/.director", setupEntry(host));
  return entry === codexEntry ? null : instructions(entry, "The installed Setup entry for this host is", "workspace-status", guide);
}

function blockBounds(bytes, installed, previous = null) {
  const start = bytes.indexOf(BEGIN);
  const end = bytes.indexOf(END);
  if (start < 0 && end < 0) return null;
  const limit = end + Buffer.byteLength(END);
  const ownedBlock = bytes.subarray(start, limit).toString("utf8");
  if (start < 0 || end < start || bytes.indexOf(BEGIN, start + Buffer.byteLength(BEGIN)) >= 0 ||
      bytes.indexOf(END, limit) >= 0 || ![installed, previous, ...historical].filter(Boolean).includes(ownedBlock)) {
    throw Error("Director routing instructions conflict with the installed block");
  }
  const head = bytes.subarray(Math.max(0, start - 2), start).equals(Buffer.from("\n\n")) ? start - 2 : start;
  const tail = bytes[limit] === 10 ? limit + 1 : limit;
  return {start, limit, head, tail, hadFile: head !== start, ownedBlock};
}

function read(file) {
  const stat = fs.lstatSync(file, {throwIfNoEntry:false});
  if (!stat) return null;
  if (!stat.isFile() || stat.isSymbolicLink()) throw Error("Select a regular Director routing instruction file");
  return fs.readFileSync(file);
}

function destinations(hosts) {
  // Shared instructions use the first installed host that writes this file.
  const result = new Map();
  for (const host of hosts) {
    if (host.bridgePath && !result.has(host.bridgePath)) result.set(host.bridgePath, host);
  }
  return result;
}

function plan(workspace, previous, selected, {verify = false, snapshot = false, overlays = {}} = {}) {
  const oldPaths = destinations(previous);
  const present = destinations(selected);
  const changes = [];
  for (const relative of new Set([...oldPaths.keys(), ...present.keys()])) {
    const file = fs.existsSync(workspace) ? composer.safe(workspace, relative) : path.join(workspace, relative);
    const before = Object.hasOwn(overlays, relative) ? Buffer.from(overlays[relative]) : read(file);
    const existing = before ? blockBounds(before, blockFor(oldPaths.get(relative)), previousFor(oldPaths.get(relative))) : null;
    if (existing && !oldPaths.has(relative)) throw Error("An existing Director routing block needs ownership inspection: " + relative);
    if (present.has(relative)) {
      const block = blockFor(present.get(relative));
      if (!existing && verify) throw Error("Missing owned Director routing instructions: " + relative);
      if (!existing) {
        const separator = before === null ? "" : "\n\n";
        const content = Buffer.concat([before || Buffer.alloc(0), Buffer.from(separator + block + "\n")]);
        changes.push({file, before, content});
      } else if (existing.ownedBlock !== block) {
        if (verify) throw Error("Director routing instructions need a workspace update: " + relative);
        const content = Buffer.concat([
          before.subarray(0, existing.start), Buffer.from(block), before.subarray(existing.limit)
        ]);
        changes.push({file, before, content});
      } else if (snapshot) {
        changes.push({file, before, content:before});
      }
    } else if (existing) {
      const content = Buffer.concat([before.subarray(0, existing.head), before.subarray(existing.tail)]);
      changes.push({file, before, content: content.length || existing.hadFile ? content : null});
    }
  }
  return changes;
}

function apply(changes) {
  for (const {file, before, content, relative} of changes) {
    const current = read(file);
    if (before === null ? current !== null : !current?.equals(before)) {
      throw Error("Director routing instructions changed during setup: " + file);
    }
    if (content === null) {
      fs.unlinkSync(file);
      continue;
    }
    fs.mkdirSync(path.dirname(file), {recursive:true});
    if (before === null) {
      fs.writeFileSync(file, content, {flag:"wx",mode:relative?0o600:0o644});
      continue;
    }
    const stage = fs.mkdtempSync(path.join(path.dirname(file), ".director-routing-"));
    try {
      const staged = path.join(stage, "instructions");
      const mode = fs.statSync(file).mode & 0o7777;
      fs.writeFileSync(staged, content, {mode});
      fs.chmodSync(staged, mode);
      if (!read(file)?.equals(before)) throw Error("Director routing instructions changed during setup: " + file);
      fs.renameSync(staged, file);
    } finally {
      fs.rmSync(stage, {recursive:true, force:true});
    }
  }
}

// Only the owned group and creation flags enter a receipt. Private surrounding
// settings stay local and never enter a preview, error message or ownership proof.
const hookFiles = {"claude-code":".claude/settings.local.json", codex:".codex/hooks.json"};
const readerNames = ["whats-next.py","workflow-state.py","director-state.py","run-workspaces.py","branch-categories.json"];
const readerDir = ".skill-tree/installation/source/common/scripts/";
const hookMarker = "skill-tree-compact-v1";
function readerProof(digests) {
  const values = readerNames.map(name=>digests[readerDir+name]);
  if (!values.every(value=>/^[a-f0-9]{64}$/.test(value))) throw Error("Missing installed compact reader");
  return composer.hash(values.join(""));
}

function compactEntry(id, proof, dedicated) {
  if (!/^[a-f0-9]{64}$/.test(proof)) throw Error("Invalid compact reader proof");
  // The host runs a POSIX command. No project string or host input becomes shell syntax.
  const program = `# ${hookMarker}
import hashlib,json,os,pathlib,sys
def main():
    raw=sys.stdin.buffer.read(65537)
    if len(raw)>65536: return
    try: event=json.loads(raw)
    except ValueError: return
    if not isinstance(event,dict): return
    if event.get("hook_event_name")!="SessionStart" or event.get("source")!="compact": return
${id==="codex"?`    import subprocess
    try:
        version=subprocess.check_output(["codex","--version"],timeout=0.5,stderr=subprocess.DEVNULL)
    except (OSError,subprocess.SubprocessError): return
    if version.strip()!=b"codex-cli 0.136.0": return`:""}
    cwd=pathlib.Path.cwd()
    if pathlib.Path(event["cwd"]).resolve()!=cwd: return
    relative="${dedicated?".skill-tree/.director/":""}${readerDir}"
    for root in (cwd,*cwd.parents):
        folder=root/relative
        if folder.is_dir(): break
    else: raise ValueError()
    digests=[]
    for name in ${JSON.stringify(readerNames)}:
        file=folder/name
        if file.resolve()!=file or not file.is_file() or file.stat().st_size>4194304: raise ValueError()
        digests.append(hashlib.sha256(file.read_bytes()).hexdigest())
    if hashlib.sha256("".join(digests).encode()).hexdigest()!="${proof}": raise ValueError()
    project=root
    args=[]
    if ${dedicated?"True":"False"}:
        args=["--director-root",str(root/".skill-tree/.director")]
        for candidate in (cwd,*cwd.parents):
            if candidate==root or (candidate/".git").exists():
                project=candidate
                break
    os.execv(sys.executable,[sys.executable,"-I","-S","-B","-X","pycache_prefix=/dev/null",str(folder/"whats-next.py"),str(project),"--compact-context",*args])
try: main()
except Exception: print("HOLD. Context unavailable. Preserve every hold and verify the installed route.")`;
  return {matcher:id==="codex"?"^compact$":"compact",hooks:[
    {type:"command",timeout:5,command:"python3 -I -B -S -c '"+program+"'"}
  ]};
}

function parseSettings(bytes) {
  if (!bytes) return {};
  try {
    const raw = new TextDecoder("utf-8",{fatal:true}).decode(bytes);
    const data = JSON.parse(raw);
    const stack = [];
    // JSON.parse accepts duplicate keys and rounds large integers. Refuse lossy rewrites.
    for (const [token] of raw.matchAll(/"(?:[^"\\]|\\.)*"\s*:?|[{}]|-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?/g)) {
      if (token==="{") stack.push(new Set());
      else if (token==="}") stack.pop();
      else if (token.endsWith(":")) {
        const key = JSON.parse(token.slice(0,-1));
        if (stack.at(-1).has(key)) throw Error();
        stack.at(-1).add(key);
      } else if (token[0]!=='"' && (!Number.isFinite(Number(token)) ||
          (Number.isInteger(Number(token))&&!Number.isSafeInteger(Number(token))))) throw Error();
    }
    const object = x=>x && typeof x==="object" && !Array.isArray(x);
    if (!object(data) || ("hooks" in data && !object(data.hooks))) throw Error();
    for (const groups of Object.values(data.hooks||{})) {
      if (!Array.isArray(groups)||!groups.every(group=>object(group)&&Array.isArray(group.hooks)
          && group.hooks.every(object))) throw Error();
    }
    return data;
  } catch {throw Error("Invalid or ambiguous project hook settings");}
}

function contextPlan(root, prior, active, selected, choice, digests, {dedicated=false,verify=false,qualify=true,relocation}={}) {
  const records = {}, changes = [], preview = [];
  for (const id of new Set([...Object.keys(prior||{}),...selected])) {
    const requested = selected.includes(id) && active.includes(id);
    if (!Object.hasOwn(hookFiles,id) || process.platform==="win32") {
      if (prior?.[id]) throw Error("Unsupported prior context host");
      preview.push({id,status:"unsupported"});
      continue;
    }
    const old = prior?.[id];
    const enable = requested && choice!==undefined ? choice : old?.enabled ?? (requested && id==="claude-code");
    if (id==="codex" && qualify && active.includes(id) && enable) {
      const probe = require("node:child_process").spawnSync("codex",["--version"],{encoding:"utf8",timeout:3000});
      if (probe.status!==0 || probe.stdout.trim()!=="codex-cli 0.136.0") throw Error("Unsupported Codex hook version. Requires codex-cli 0.136.0");
    }
    const enabled = active.includes(id) && enable;
    if (!enabled && !old?.enabled) {
      if (old || requested && choice===false) records[id]={enabled:false};
      preview.push({id,status:records[id]?"disabled":"inactive"});
      continue;
    }
    const relative = hookFiles[id];
    const file = fs.existsSync(root)?composer.safe(root,relative):path.join(root,relative);
    const stat = fs.lstatSync(file,{throwIfNoEntry:false});
    if (stat && (!stat.isFile() || stat.nlink!==1 || stat.size>1048576)) throw Error("Unsafe project hook settings");
    const before = read(file);
    const data = parseSettings(before);
    const groups = data.hooks?.SessionStart||[];
    const marked = Object.values(data.hooks||{}).flat().filter(group=>JSON.stringify(group).includes(hookMarker));
    const previous = old?.enabled ? compactEntry(id,old.proof,dedicated) : null;
    if (relocation && verify && !dedicated && before===null && id==="claude-code" && enabled
        && old?.enabled===true && old.created===true && old.hooks===true && old.groups===true
        && Object.keys(old).length===5 && old.proof===readerProof(digests)) {
      const content = Buffer.from(JSON.stringify({hooks:{SessionStart:[previous]}},null,2)+"\n");
      relocation.push({relative,content});
      records[id] = old;
      continue;
    }
    if (previous ? marked.length!==1 || !groups.includes(marked[0]) || composer.json(marked[0])!==composer.json(previous)
                 : marked.length) throw Error("Unowned, missing, duplicate or edited compact hook in "+relative);
    const proof = enabled ? readerProof(digests) : null;
    const entry = enabled ? compactEntry(id,proof,dedicated) : null;
    if (enabled) {
      records[id] = {enabled:true,proof,created:old?.enabled?old.created:!before,
        hooks:old?.enabled?old.hooks:!data.hooks,groups:old?.enabled?old.groups:!data.hooks?.SessionStart};
    } else records[id]={enabled:false};
    const changed = composer.json(entry)!==composer.json(previous);
    if (verify && changed) throw Error("Compact context reader or settings need a verified update");
    const status = !enabled?"remove":id==="codex"?"requires trusted project and manual hook review":"configured";
    preview.push({id,status,relative,event:"SessionStart",entry,changed,native_execution:"unverified"});
    if (!changed) continue;
    if (!previous) groups.push(entry);
    else groups.splice(groups.indexOf(marked[0]),1,...(entry?[entry]:[]));
    data.hooks??={};
    data.hooks.SessionStart=groups;
    if (!entry && old.groups && !groups.length) delete data.hooks.SessionStart;
    if (!entry && old.hooks && !Object.keys(data.hooks).length) delete data.hooks;
    let content = !entry && old.created && !Object.keys(data).length ? null :
      Buffer.from(JSON.stringify(data,null,2)+"\n");
    if (previous && entry) {
      // Coordinated workspace journals retain only the old and new digest.
      const parts=before.toString("utf8").split(old.proof);
      if (parts.length!==2) throw Error("Ambiguous compact reader digest in settings");
      content=Buffer.from(parts.join(proof));
      if (composer.json(parseSettings(content))!==composer.json(data)) throw Error("Unexpected compact command update");
    }
    if (content?.length>1048576) throw Error("Project hook settings exceed the size limit");
    changes.push({file,relative,before,content});
  }
  return {records,changes,preview};
}

module.exports = {contextPlan, hookFiles, plan, apply, setupEntry, workflowGuidance, priorWorkflowGuidance};
