"""Offline GUI audit acceptance tests (findings 01-58, except user-skipped 21).

Runs the reproducible GUI build (requires Node.js and esbuild; see BUILD.md) and
executes tools/gui_audit_tests.cjs against both generated bundles (1080p A, 4K C).
No console, network or real save is touched.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / 'gui-fixes-v0.7.0' / 'build_gui_fix7.py'
TESTS = ROOT / 'tools' / 'gui_audit_tests.cjs'
EXTRA_TESTS = ROOT / 'tools' / 'Zusatztests.cjs'
SONDER_TESTS = ROOT / 'tools' / 'Sonderfaelle.cjs'
V011_TESTS = ROOT / 'tools' / 'build_v011_tests.cjs'


def _find_esbuild():
    cands = [os.environ.get('ESBUILD'), shutil.which('esbuild'), str(ROOT / 'tools' / 'esbuild' / 'esbuild.exe'),
             str(pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'esbuild_tmp' / 'node_modules' / '.bin' / 'esbuild.cmd'),
             str(pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'esbuild_tmp' / 'node_modules' / '@esbuild' / 'win32-x64' / 'esbuild.exe')]
    return next((c for c in cands if c and pathlib.Path(c).exists()), None)


@unittest.skipUnless(shutil.which('node'), 'Node.js is required for GUI tests')
class GuiAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _find_esbuild():
            raise unittest.SkipTest('esbuild is required for the GUI bundle (install with: npm install esbuild, or set ESBUILD)')
        r = subprocess.run([sys.executable, str(BUILD)], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        if r.returncode != 0:
            raise AssertionError('GUI build failed: ' + (r.stdout + r.stderr)[-3000:])

    def _run(self, variant):
        pre = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / f'v070_gdb_{variant}.pre.js'
        self.assertTrue(pre.exists(), f'missing built bundle {pre}')
        r = subprocess.run(['node', str(TESTS), str(pre)], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        self.assertEqual(r.returncode, 0, f'variant {variant} failed:\n' + (r.stdout + r.stderr)[-5000:])
        self.assertIn('0 failed', r.stdout)
        return r.stdout

    def test_variant_a_1080p(self):
        out = self._run('A')
        self.assertIn('RESULT 47 passed, 0 failed', out)

    def test_variant_c_4k(self):
        out = self._run('C')
        self.assertIn('RESULT 47 passed, 0 failed', out)

    def _run_extra(self, variant):
        import re
        pre = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / f'v070_gdb_{variant}.pre.js'
        self.assertTrue(pre.exists(), f'missing built bundle {pre}')
        r = subprocess.run(['node', str(EXTRA_TESTS), str(pre), str(ROOT / 'tools')], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        self.assertEqual(r.returncode, 0, f'extra probes {variant} failed:\n' + (r.stdout + r.stderr)[-5000:])
        m = re.search(r'passed:\s*(\d+),\s*failures:\s*(\d+),\s*errors:\s*(\d+)', r.stdout)
        self.assertTrue(m, 'probe summary missing: ' + r.stdout[-500:])
        self.assertEqual((int(m.group(1)), int(m.group(2)), int(m.group(3))), (37, 0, 0), r.stdout[-1500:])

    def _run_sonder(self, variant):
        import re
        pre = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / f'v070_gdb_{variant}.pre.js'
        r = subprocess.run(['node', str(SONDER_TESTS), str(pre), str(ROOT / 'tools')], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        self.assertEqual(r.returncode, 0, f'special cases {variant} failed:\n' + (r.stdout + r.stderr)[-5000:])
        m = re.search(r'passed:\s*(\d+),\s*failures:\s*(\d+),\s*errors:\s*(\d+)', r.stdout)
        self.assertTrue(m, 'special-case summary missing: ' + r.stdout[-500:])
        self.assertEqual((int(m.group(1)), int(m.group(2)), int(m.group(3))), (48, 0, 0), r.stdout[-1500:])

    def test_third_audit_special_cases_a(self):
        self._run_sonder('A')

    def test_third_audit_special_cases_c(self):
        self._run_sonder('C')

    def test_negative_control_broken_grid_is_detected(self):
        """#43: a deliberately broken copy (wrong Re-Region card focus keys) must make T16 fail."""
        pre = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / 'v070_gdb_A.pre.js'
        src = pre.read_text(encoding='utf-8')
        self.assertIn('"reCard_"', src)
        broken_src = src.replace('"reCard_"', '"reCardBroken_"')
        broken = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / 'v070_gdb_broken_grid.pre.js'
        try:
            broken.write_text(broken_src, encoding='utf-8')
            r = subprocess.run(['node', str(EXTRA_TESTS), str(broken), str(ROOT / 'tools')], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
            self.assertNotEqual(r.returncode, 0, 'broken grid copy must not pass the probes')
            self.assertTrue(('ABWEICHUNG T16' in r.stdout) or ('TESTFEHLER T16' in r.stdout), r.stdout[-1200:])
            # missing last group must fail the functional card/back check
            src2 = src.replace('const reGroups = getReGroups();', 'const reGroups = getReGroups().slice(0, -1);')
            self.assertNotEqual(src2, src, 'mutation applied')
            broken.write_text(src2, encoding='utf-8')
            r2 = subprocess.run(['node', str(EXTRA_TESTS), str(broken), str(ROOT / 'tools')], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
            self.assertNotEqual(r2.returncode, 0, 'missing-last-group copy must not pass T16')
            self.assertTrue(('ABWEICHUNG T16' in r2.stdout) or ('TESTFEHLER T16' in r2.stdout), r2.stdout[-1200:])
            # lost check response must fail the re-entry probe
            src3 = src.replace('setCheck(k, v);', ';')
            self.assertNotEqual(src3, src, 'effect mutation applied')
            broken.write_text(src3, encoding='utf-8')
            r3 = subprocess.run(['node', str(SONDER_TESTS), str(broken), str(ROOT / 'tools')], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
            self.assertNotEqual(r3.returncode, 0, 'lost-response copy must not pass special cases')
            self.assertIn('N37', r3.stdout)
            self.assertRegex(r3.stdout, r'(ABWEICHUNG|TESTFEHLER) N37')
        finally:
            try:
                broken.unlink()
            except OSError:
                pass

    def _run_v011(self, variant):
        import re
        pre = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / f'v070_gdb_{variant}.pre.js'
        self.assertTrue(pre.exists(), f'missing built bundle {pre}')
        r = subprocess.run(['node', str(V011_TESTS), str(pre)], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        self.assertEqual(r.returncode, 0, f'v0.11 suite {variant} failed:\n' + (r.stdout + r.stderr)[-6000:])
        m = re.search(r'RESULT\s+(\d+) passed,\s+(\d+) failed', r.stdout)
        self.assertTrue(m, 'v0.11 summary missing: ' + r.stdout[-500:])
        self.assertEqual((int(m.group(1)), int(m.group(2))), (30, 0), r.stdout[-3000:])

    def test_build_v011_suite_a(self):
        self._run_v011('A')

    def test_build_v011_suite_c(self):
        self._run_v011('C')

    def test_qa_fix_regression_a(self):
        self._run_qa_fixes('A')

    def test_qa_fix_regression_c(self):
        self._run_qa_fixes('C')

    def _run_qa_fixes(self, variant):
        pre = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / f'v070_gdb_{variant}.pre.js'
        script = ROOT / 'tools' / 'gui_fix_regression_tests.cjs'
        r = subprocess.run(['node', str(script), str(pre)], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        self.assertEqual(r.returncode, 0, f'QA fix regression {variant} failed:\n' + (r.stdout + r.stderr)[-6000:])
        self.assertIn('RESULT 14 passed, 0 failed', r.stdout)

    def test_second_audit_probes_a(self):
        self._run_extra('A')

    def test_second_audit_probes_c(self):
        self._run_extra('C')

    def test_image_slot_and_minification(self):
        env = os.environ.copy()
        # build report is printed by build script; verify image exists and is 64 MiB and eboot unchanged size
        version = (ROOT / 'VERSION').read_text(encoding='ascii').strip()
        img = ROOT / 'gui-fixes-v0.7.0' / f'PS5_SaveGuard_GUI_v{version}_Motion.exfat'
        self.assertTrue(img.exists())
        self.assertEqual(img.stat().st_size, 67108864)
        pre = pathlib.Path(tempfile.gettempdir()) / 'opencode' / 'review_v030' / 'v070_gdb_A.pre.js'
        src = pre.read_text(encoding='utf-8')
        self.assertNotIn('Date.prototype.toISOString', src)
        self.assertNotIn('toISOString(', src)
        self.assertIn('buildReRegionGroups', src)
        # translations: all literal t() keys have a 9-language row and placeholders match
        import importlib.util, json, re
        spec = importlib.util.spec_from_file_location('build_gui_fix7_test', BUILD)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        s = src.index('var translations = ') + len('var translations = ')
        depth = 0; instr = False; esc = False; end = None
        for i in range(s, len(src)):
            ch = src[i]
            if instr:
                if esc: esc = False
                elif ch == '\\': esc = True
                elif ch == '"': instr = False
                continue
            if ch == '"': instr = True
            elif ch == '{': depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0: end = i + 1; break
        base = json.loads(src[s:end]); allkeys = {**base, **mod.EXTRA_TR}
        for k, row in mod.EXTRA_TR.items():
            self.assertEqual(len(row), 9, k)
            self.assertTrue(all(isinstance(x, str) and x.strip() for x in row), k)
            self.assertEqual(sorted(re.findall(r'\{\d+\}', k)), sorted(re.findall(r'\{\d+\}', row[0])), k)
        for m in re.finditer(r'(?<![A-Za-z0-9_.])t\("((?:[^"\\]|\\.)*)"', src):
            try: k = json.loads('"' + m.group(1) + '"')
            except Exception: continue
            self.assertTrue(k in allkeys, 'missing translation row: ' + k)


if __name__ == '__main__':
    unittest.main()
