"""Literal spans and local references must leave diagnostic locations intact."""
from pathlib import Path
import runpy
import unittest

rules = runpy.run_path(str(Path(__file__).resolve().parents[1]/'common/scripts/validate-document-rules.py'))
diagnostics = rules['diagnostics']


class ProseLiteralTests(unittest.TestCase):
    def test_literal_and_reference_reports_pass_strict_validation(self):
        for text in ('Task-based file I/O and I/O-bound jobs.',
                     'Keep «Проверка очереди» and “Изменения” as section titles.',
                     'The report check itself preserves offsets.', 'The task fixes no defect itself.',
                     'The helper returns the strings without their paths.',
                     'Read the records and sort them.', 'Open the file and copy it.',
                     'The parser groups entries before saving them.',
                     'This command checks the queue.', 'Use this task for delivery.'):
            with self.subTest(text=text):
                self.assertEqual(rules['check_text'](text, warnings_as_errors=True), [])

    def test_preserve_exact_offsets_and_unterminated_quotes(self):
        text = 'I/O «Проверка» I.\nRead «Задача» Ошибка.\n«Открытая строка\nIt fails.'
        self.assertEqual(len(text),len(rules['prose'](text)))
        self.assertEqual([(d['excerpt'], d['line'], d['column']) for d in diagnostics(text)],
                         [('I',1,16), ('Ошибка',2,15), ('Открытая',3,2), ('строка',3,11), ('It',4,1)])

    def test_unknown_entities_and_ambiguous_subjects_still_fail(self):
        for text,expected in [('It stores their settings.', ['It','their']),
                              ('The parser keeps them sorted.', ['them']),
                              ('The parser waits for them.', ['them']),
                              ('This is a test.', ['This']),
                              ('Fix the fixture so its output stays stable.', ['its']),
                              ('I/O logs. I run checks.', ['I']),
                              ('Compare the files. Sort them.', ['them']),
                              ('Open the folder and the document and copy it.', ['it']),
                              ('This is ambiguous.', ['This']), ('This fails.', ['This']),
                              ('Run this.', ['this']), ('Itself alone.', ['Itself'])]:
            with self.subTest(text=text):
                self.assertEqual([d['excerpt'] for d in diagnostics(text)],expected)


if __name__ == '__main__':
    unittest.main()
