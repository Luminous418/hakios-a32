"""Host-only tests for the v2 input layout. All bytes are synthetic."""
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PAGE = 2048
STUB = bytes(56) + b'ARM\x64' + bytes(4)


def sample():
    header = bytearray(PAGE)
    header[:8] = b'ANDROID!'
    struct.pack_into('<9I', header, 8, len(STUB), 0, 4, 0, 4, 0, 0, PAGE, 2)
    struct.pack_into('<IQII', header, 1632, 4, 4 * PAGE, 1660, 4)
    parts = (STUB, b'RAM!', b'2ND!', b'RDO!')
    return header + b''.join(p.ljust(PAGE, b'\0') for p in parts) + b'DTB!'


class InputLayoutTest(unittest.TestCase):
    def run_tool(self, data, optimize=False, stub=STUB):
        with tempfile.TemporaryDirectory() as tmp:
            src, program, out = [Path(tmp, n) for n in ('source', 'stub', 'output')]
            src.write_bytes(data)
            program.write_bytes(stub)
            out.write_bytes(b'keep')
            cmd = [sys.executable] + (['-O'] if optimize else [])
            cmd.extend([str(Path(__file__).with_name('chainboot.py')), str(src), str(program), str(out)])
            run = subprocess.run(cmd, text=True, capture_output=True)
            with out.open('rb') as f:
                return run, f.read(6 * PAGE)

    def test_short_sections_leave_previous_output_alone(self):
        for offset, name in enumerate(('kernel', 'ramdisk', 'second', 'recovery DTBO', 'DTB'), 1):
            with self.subTest(name=name):
                end = offset * PAGE + (len(STUB) if offset == 1 else 4)
                run, output = self.run_tool(sample()[:end - 1])
                self.assertNotEqual(run.returncode, 0)
                self.assertIn('truncated ' + name, run.stderr)
                self.assertEqual(output, b'keep')

    def test_header_checks_also_run_under_optimization(self):
        bad_page = sample()
        struct.pack_into('<I', bad_page, 36, 0)
        bad_kernel = sample()
        bad_kernel[PAGE + 56] = 0
        bad_version = sample()
        struct.pack_into('<I', bad_version, 40, 3)
        for i, data in enumerate((sample()[:60], bad_page, b'badmagic' + sample()[8:],
                                  bad_version, bad_kernel)):
            with self.subTest(case=i):
                run, output = self.run_tool(data, optimize=True)
                self.assertNotEqual(run.returncode, 0)
                self.assertNotIn('Traceback', run.stderr)
                self.assertEqual(output, b'keep')

    def test_bad_program_is_rejected_under_optimization(self):
        for stub in (b'', STUB + bytes(0x40000)):
            with self.subTest(size=len(stub)):
                run, output = self.run_tool(sample(), optimize=True, stub=stub)
                self.assertNotEqual(run.returncode, 0)
                self.assertNotIn('Traceback', run.stderr)
                self.assertEqual(output, b'keep')

    def test_absent_optional_sections(self):
        data = sample()[:PAGE + len(STUB)]
        for field in (16, 24, 1632, 1648):
            struct.pack_into('<I', data, field, 0)
        run, _ = self.run_tool(data)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_last_section_needs_no_trailing_padding(self):
        run, output = self.run_tool(sample())
        self.assertEqual(run.returncode, 0, run.stderr)
        for page, marker in enumerate((b'RAM!', b'2ND!', b'RDO!', b'DTB!'), 2):
            self.assertEqual(output[page * PAGE:page * PAGE + 4], marker)


if __name__ == '__main__':
    unittest.main()
