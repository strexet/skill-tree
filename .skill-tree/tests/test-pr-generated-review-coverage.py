"""Match every grouped path to the exact Git diff and the actual composer output."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('pr_projection', SOURCE/'common/scripts/pr-review-state.py')
PR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(PR)


class GeneratedCoverage(unittest.TestCase):
    def test_native_generator_and_full_git_diff_cover_each_path_once(self):
        with tempfile.TemporaryDirectory() as working:
            base = Path(working).resolve()
            root, project = base/'source', base/'example'
            tree = root/'.skill-tree'
            root.mkdir(); project.mkdir()
            (project/'package.json').write_text('{"scripts":{"test":"node --test"}}')
            for name in ('bin','lib','common','domains','src','templates','config','tests/fixtures/director'):
                shutil.copytree(SOURCE/name, tree/name, ignore=shutil.ignore_patterns('__pycache__'))
            def git(*args):
                return PR.ws.local_git_text(root, '-c', 'user.name=Review Fixture', '-c', 'user.email=fixture@example.invalid', *args)
            git('init','-b','develop')
            canonical = '.skill-tree/common/references/validation-policy.md'
            operations = ['skill-tree-implement-all','skill-tree-work-through-next','skill-tree-full-cycle','skill-tree-implement-next-future-task']
            def generate():
                program = "const c=require(process.argv[1]);const built=c.compose(process.argv[2],c.resolveProfile(process.argv[2],process.argv[3],'general'),JSON.parse(process.argv[4]));process.stdout.write(JSON.stringify(Object.fromEntries(Object.entries(built.packages).map(([name,files])=>[name,files['references/validation-policy.md']]))));"
                data = json.loads(subprocess.check_output(['node','-e',program,str(tree/'lib/composer.js'),str(tree),str(project),json.dumps(operations)]))
                paths = []
                for name, content in data.items():
                    path = '.skill-tree/skills/general/'+name+'/references/validation-policy.md'
                    self.assertEqual(content, (root/canonical).read_text())
                    (root/path).parent.mkdir(parents=True,exist_ok=True)
                    (root/path).write_text(content)
                    paths.append(path)
                self.assertEqual(len(paths), 4)
                return paths
            paths = generate()
            git('add','.'); git('commit','-m','Initial registered resources'); old=git('rev-parse','HEAD')
            with (root/canonical).open('a') as source:
                source.write('\nReviewed fixture rule.\n')
            generate()
            with (root/paths[1]).open('a') as altered:
                altered.write('independent generated change\n')
            (root/paths[2]).chmod(0o755)
            renamed = paths[3]+'.renamed'
            (root/paths[3]).rename(root/renamed)
            git('add','.'); git('commit','-m','Generate reviewed and exceptional copies')
            def view():
                head = git('rev-parse','HEAD')
                files = git('diff','--name-only',old+'...'+head).splitlines()
                return PR.generated_review_projection(root,old,head,files),files
            summary,files = view()
            self.assertEqual(set(summary['copies']),{canonical})
            copied = summary['copies'][canonical]
            self.assertEqual(copied['paths'], [paths[0]])
            self.assertEqual((copied['before_blob'],copied['after_blob']), (git('rev-parse',old+':'+paths[0]), git('rev-parse','HEAD:'+paths[0])))
            self.assertEqual(set(summary['individual'])|set(copied['paths']),set(files))
            self.assertFalse(set(summary['individual'])&set(copied['paths']))
            self.assertEqual(set(summary['individual']),{canonical, paths[1],paths[2],renamed})
            self.assertIn('independent generated change', subprocess.check_output(summary['full_diff_argv']+[paths[1]],cwd=root,text=True))
            for registration in ('config/flavors.json','config/resource-map.json'):
                location = tree/registration
                location.write_text(location.read_text()+'\n')
                git('add',str(location)); git('commit','-m','Change registration')
                changed,files=view()
                self.assertFalse(changed['copies'])
                self.assertEqual(changed['individual'],sorted(files))
                git('revert','--no-edit','HEAD')


if __name__ == '__main__':
    unittest.main()
