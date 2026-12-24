#!/usr/bin/env python3
"""Validate retained live Claude Code tool inventories of the installed role agents.

Every `.skill-tree/run-evidence/<run-id>/role-agents-live.json` file records one fresh
Claude Code session. Missing evidence fails: a live session is a prerequisite, never a pass.
"""
import json
import pathlib
import subprocess
import sys
import unittest

SOURCE = pathlib.Path(__file__).resolve().parents[1]
REPOSITORY = SOURCE.parent
EVIDENCE = 'role-agents-live.json'


def generation():
    script = ('const a=require(process.argv[1]);const out={};'
              'for(const role of Object.keys(a.ROLES)){const head=a.frontmatter(role);'
              'const get=k=>{const m=new RegExp("^"+k+": (.*)$","m").exec(head);return m?m[1].split(", "):null;};'
              'out[role]={tools:get("tools"),disallowedTools:get("disallowedTools")};}'
              'console.log(JSON.stringify({allowlists:out}));')
    result = subprocess.run(['node', '-e', script, str(SOURCE / 'src/claude/role-agents.js')],
                            capture_output=True, text=True, check=True, timeout=60)
    return json.loads(result.stdout)


def evidence_files():
    return sorted((REPOSITORY / '.skill-tree/run-evidence').glob('*/' + EVIDENCE))


class LiveRoleAgentInventory(unittest.TestCase):
    def test_live_evidence_covers_current_allowlists(self):
        # Model, effort and role text changes keep older evidence valid; a changed tool allowlist needs a new live session.
        current = generation()['allowlists']
        recorded = [json.loads(path.read_text(encoding='utf-8')).get('allowlists') for path in evidence_files()]
        self.assertIn(current, recorded, 'Record a fresh live Claude Code session for the current tool allowlists in '
                      '.skill-tree/run-evidence/<run-id>/' + EVIDENCE)

    def test_live_inventory_matches_recorded_allowlists(self):
        for path in evidence_files():
            with self.subTest(evidence=str(path.relative_to(REPOSITORY))):
                record = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(record.get('schema'), 1)
                self.assertTrue(record.get('claude_code_version'))
                self.assertEqual(record.get('session', {}).get('fresh'), True)
                allowlists = record.get('allowlists', {})
                self.assertIsInstance(allowlists, dict)
                self.assertTrue(allowlists, 'evidence records the role allowlists it observed')
                self.assertTrue(record.get('agent_files'), 'evidence binds the observed agent file digests')
                roles = record.get('roles', {})
                # Each file is judged against its own recorded roles, so later role changes keep older evidence valid.
                read_only = [role for role, rule in allowlists.items() if rule.get('tools')]
                writing = [role for role, rule in allowlists.items() if not rule.get('tools')]
                self.assertTrue(read_only, 'evidence covers at least one read-only role')
                for role in read_only:
                    tools = roles.get(role, {}).get('tools')
                    self.assertIsInstance(tools, list, role + ' tool list is recorded')
                    # A host build can omit a built-in such as Grep or Glob; nothing outside the allowlist may appear.
                    self.assertIn('Read', tools, role + ' receives Read')
                    self.assertLessEqual(set(tools), set(allowlists[role]['tools']), role + ' receives only allowlisted tools')
                    self.assertFalse([tool for tool in tools if tool.startswith('mcp__')], role + ' receives no MCP schemas')
                for role in writing:
                    blocked = allowlists[role].get('disallowedTools') or []
                    prefixes = tuple(entry[:-1] for entry in blocked if entry.endswith('*'))
                    servers = {entry.split('__')[1] for entry in blocked if entry.count('__') >= 2}
                    self.assertTrue(servers, role + ' blocklist names app servers')
                    tools = roles.get(role, {}).get('tools')
                    deferred = roles.get(role, {}).get('deferred_mcp_servers')
                    self.assertIsInstance(tools, list, role + ' tool list is recorded')
                    self.assertIsInstance(deferred, list, role + ' deferred MCP servers are recorded')
                    for tool in ('Edit', 'Write', 'Skill', 'ToolSearch'):
                        self.assertIn(tool, tools, role + ' keeps ' + tool)
                    self.assertFalse([tool for tool in tools if tool.startswith(prefixes)], role + ' receives no app MCP schemas')
                    self.assertFalse(set(deferred) & servers, role + ' defers no app MCP server')
                probe = record.get('probe', {})
                for field in ('mcp_server_tool_supported', 'mcp_server_wildcard_supported'):
                    self.assertIsInstance(probe.get(field), bool, field + ' is recorded')
                self.assertIsInstance(probe.get('observed_tools'), list)
                self.assertIsInstance(probe.get('declared_tools'), list)


if __name__ == '__main__':
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
