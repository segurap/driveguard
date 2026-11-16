#!/usr/bin/env python3
"""Record AWSIM's ROS camera as MP4, timestamped PNGs, or both."""

import argparse
import json
import time
from pathlib import Path

import cv2
import rclpy
from cv_bridge import CvBridge
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image


class CameraRecorder(Node):
    def __init__(self, args):
        super().__init__("driveguard_camera_recorder")
        self.args = args
        self.bridge = CvBridge()
        self.writer = None
        self.next_frame_at = 0.0
        self.frame_count = 0
        self.video_frame_count = 0
        self.args.output_dir.mkdir(parents=True, exist_ok=True)
        self.timing = (self.args.output_dir / 'timing.jsonl').open('x') if args.video else None
        self.create_subscription(Image, args.topic, self.on_image, qos_profile_sensor_data)
        self.get_logger().info(f"Recording {args.topic} to {args.output_dir}")

    def on_image(self, msg):
        now = time.monotonic()
        captured_unix_s = time.time()
        if now < self.next_frame_at:
            return
        self.next_frame_at = now + 1.0 / self.args.fps
        try:
            frame = self.bridge.imgmsg_to_cv2(msg, desired_encoding="bgr8")
        except Exception as exc:
            self.get_logger().error(f"Could not decode camera frame: {exc}")
            return

        if self.args.video:
            if self.writer is None:
                height, width = frame.shape[:2]
                path = self.args.output_dir / "camera.mp4"
                self.writer = cv2.VideoWriter(
                    str(path), cv2.VideoWriter_fourcc(*"mp4v"), self.args.fps, (width, height)
                )
                if not self.writer.isOpened():
                    self.get_logger().error(f"Could not open video file: {path}")
                    self.writer.release()
                    self.writer = None
                    self.args.video = False
            if self.writer is not None:
                self.writer.write(frame)
                self.timing.write(json.dumps({
                    'frame': self.video_frame_count,
                    'media_s': self.video_frame_count / self.args.fps,
                    'captured_unix_s': captured_unix_s,
                    'monotonic_s': now,
                }) + '\n')
                self.video_frame_count += 1

        if self.args.png_every and self.frame_count % self.args.png_every == 0:
            stamp = msg.header.stamp
            path = self.args.output_dir / f"camera_{stamp.sec}_{stamp.nanosec:09d}.png"
            if not cv2.imwrite(str(path), frame):
                self.get_logger().error(f"Could not write image: {path}")
        self.frame_count += 1

    def close(self):
        if self.writer is not None:
            self.writer.release()
        if self.timing is not None:
            self.timing.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", default="/sensing/camera/traffic_light/image_raw")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--fps", type=float, default=5.0)
    parser.add_argument("--png-every", type=int, default=0, help="Save every Nth recorded frame as PNG")
    parser.add_argument("--no-video", dest="video", action="store_false")
    args = parser.parse_args()
    if args.fps <= 0 or args.png_every < 0 or (not args.video and not args.png_every):
        parser.error("Provide positive --fps and at least one of video or --png-every")

    rclpy.init()
    recorder = CameraRecorder(args)
    try:
        rclpy.spin(recorder)
    except KeyboardInterrupt:
        pass
    finally:
        recorder.close()
        recorder.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
