"""Request an abort by run ID on the current simulation ROS graph."""

import argparse
import hashlib
import sys


def service_name(run_id):
    token = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    return f"/driveguard/abort/run_{token}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="run ID printed by run_scenario")
    args = parser.parse_args(argv)

    import rclpy
    from std_srvs.srv import Trigger

    rclpy.init(args=[])
    node = rclpy.create_node("driveguard_abort_client")
    try:
        client = node.create_client(Trigger, service_name(args.run_id))
        if not client.wait_for_service(timeout_sec=2.0):
            print(f"No active run to abort in this ROS domain ({args.run_id}).", file=sys.stderr)
            return 2
        future = client.call_async(Trigger.Request())
        rclpy.spin_until_future_complete(node, future, timeout_sec=2.0)
        if not future.done():
            print("Abort acknowledgment timed out. Check the runner result.", file=sys.stderr)
            return 2
        response = future.result()
        print(response.message, file=sys.stdout if response.success else sys.stderr)
        return 0 if response.success else 2
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    sys.exit(main())
