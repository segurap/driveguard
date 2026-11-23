"""Check recorder timing without requiring ROS, OpenCV, or a GPU."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch


class CameraTimingTests(unittest.TestCase):
    def test_only_written_frames_receive_media_indices(self):
        workspace = os.environ.get('DRIVEGUARD_ENV_DIR')
        if not workspace:
            self.skipTest('Set DRIVEGUARD_ENV_DIR to a checkout with frame timing support')
        recorder = Path(workspace) / 'scripts/record_ros_camera.py'
        if not recorder.is_file():
            self.fail(f'Recorder fixture missing: {recorder}')
        class Node:
            def __init__(self, name): pass
            def create_subscription(self, *args): pass
            def get_logger(self): return MagicMock()
        cv2 = MagicMock()
        bridge = MagicMock()
        bridge.CvBridge.return_value.imgmsg_to_cv2.return_value = SimpleNamespace(shape=(48,64,3))
        modules = {'cv2':cv2, 'cv_bridge':bridge, 'rclpy':MagicMock(),
                   'rclpy.node':SimpleNamespace(Node=Node),
                   'rclpy.qos':SimpleNamespace(qos_profile_sensor_data=object()),
                   'sensor_msgs':MagicMock(), 'sensor_msgs.msg':SimpleNamespace(Image=object)}
        with tempfile.TemporaryDirectory() as temporary, patch.dict('sys.modules', modules):
            spec = importlib.util.spec_from_file_location('camera_recorder', recorder)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            args = SimpleNamespace(output_dir=Path(temporary),video=True,fps=5,png_every=0,topic='/camera')
            instance = module.CameraRecorder(args)
            with patch.object(module.time, 'monotonic', side_effect=[10,10.05,10.3]), \
                 patch.object(module.time, 'time', side_effect=[100,100.05,100.3]):
                for _ in range(3): instance.on_image(object())
            instance.close()
            rows = [json.loads(line) for line in (Path(temporary)/'timing.jsonl').read_text().splitlines()]
            self.assertEqual([r['frame'] for r in rows], [0,1])
            self.assertEqual([r['media_s'] for r in rows], [0,.2])
            self.assertEqual([r['captured_unix_s'] for r in rows], [100,100.3])
            self.assertEqual(cv2.VideoWriter.return_value.write.call_count, 2)


if __name__ == '__main__':
    unittest.main()
