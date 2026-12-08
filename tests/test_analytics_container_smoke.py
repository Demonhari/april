"""Real local-container verification; never provisions software during tests."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from container_analytics import AnalyticsSession
from dataset_analysis import load_dataset


@unittest.skipUnless(os.environ.get("APRIL_REQUIRE_CONTAINER_ANALYTICS") == "1",
                     "Real Python container smoke requires explicit APRIL_REQUIRE_CONTAINER_ANALYTICS=1 and prior setup")
class AnalyticsContainerSmokeTests(unittest.TestCase):
    def test_real_stateful_pandas_charts_and_network_denial(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.csv"; path.write_text("x,y\n1,2\n2,4\n3,6\n")
            dataset = load_dataset(path)
        with patch.dict(os.environ, {"APRIL_ANALYTICS_TEST_SECRET": "must-never-enter-container"}):
            session = AnalyticsSession("offline-owner", "offline-chat", {dataset.id: dataset})
        try:
            first = session.run("total=pd.to_numeric(df['y']).sum(); print(int(total)); plt.plot(pd.to_numeric(df['x']),pd.to_numeric(df['y']))")
            self.assertEqual(first["status"], "complete"); self.assertEqual(first["stdout"], "12\n")
            self.assertTrue(first["artifacts"])
            metadata, data = session.artifact(first["artifacts"][0]["artifact_id"])
            self.assertEqual(metadata["name"], "plot-01-01.png"); self.assertTrue(data.startswith(b"\x89PNG"))
            second = session.run("import os,socket\nprint(int(total*2))\nassert os.environ.get('APRIL_ANALYTICS_TEST_SECRET') is None\ntry:\n socket.socket(socket.AF_INET,socket.SOCK_STREAM)\nexcept PermissionError:\n print('network denied')\nelse:\n raise AssertionError('network allowed')")
            self.assertEqual(second["status"], "complete"); self.assertEqual(second["stdout"], "24\nnetwork denied\n")
            supervisor = session.run("import os\nassert os.getppid()==1\nfor path in ['/proc/1/mem','/proc/1/fd/0']:\n try:\n  fd=os.open(path,os.O_RDWR)\n except PermissionError:\n  print('supervisor protected')\n else:\n  os.close(fd); raise AssertionError('supervisor access allowed')")
            self.assertEqual(supervisor["status"], "complete")
            self.assertEqual(supervisor["stdout"], "supervisor protected\nsupervisor protected\n")
        finally:
            session.close()
        self.assertFalse(session.status()["active"])


if __name__ == "__main__":
    unittest.main()
