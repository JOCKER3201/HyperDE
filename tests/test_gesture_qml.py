"""The gestureNavigation plugin's logic (swipe decisions, overview layout), run through Qt's QML test runner."""

import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNERS = ("qmltestrunner6", "qmltestrunner", "/usr/lib/qt6/bin/qmltestrunner", "/usr/lib64/qt6/bin/qmltestrunner")


def find_runner():
    for name in RUNNERS:
        if os.path.isabs(name):
            if os.access(name, os.X_OK):
                return name
        elif shutil.which(name):
            return shutil.which(name)
    return None


class GestureNavigationLogic(unittest.TestCase):
    def test_qml_tests_pass(self):
        runner = find_runner()
        if runner is None:
            self.skipTest("Qt's qmltestrunner is not installed")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        result = subprocess.run(
            [runner, "-input", os.path.join(HERE, "qml")],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
