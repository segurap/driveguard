import unittest

from driveguard_scenario_runner.fault_policy import FaultPolicy, FaultPolicyError


class FaultPolicyTest(unittest.TestCase):
    def test_clock_observation_precedes_first_delayed_message(self):
        policy = FaultPolicy("message_delay", 2, 3, delay_s=1)
        policy.arm(10)
        policy.tick(11.9, 100)
        self.assertIsNone(policy.report()["window_entry"])

        policy.tick(12.02, 101)
        self.assertIsNone(policy.report()["first_effect"])
        policy.process("GNSS fix", 12.48, 102)
        self.assertEqual(policy.report()["window_entry"], {"sim_s": 12.02, "wall_s": 101})
        self.assertEqual(policy.report()["first_effect"], {"sim_s": 12.48, "wall_s": 102})

    def test_window_entry_is_unavailable_if_clock_skips_window(self):
        policy = FaultPolicy("gnss_loss", 2, 3)
        policy.arm(10)
        policy.tick(15, 101)
        self.assertIsNone(policy.report()["window_entry"])

    def test_dropouts_and_cleanup(self):
        for kind in ("lidar_dropout", "gnss_loss"):
            p = FaultPolicy(kind, 2, 3)
            p.arm(10)
            self.assertEqual(p.process("before", 11, 100), ["before"])
            self.assertEqual(p.process("drop", 12, 101), [])
            self.assertEqual(p.process("after", 15, 104), ["after"])
            p.close(15, 105)
            p.close(16, 106)
            r = p.report()
            self.assertEqual(r["first_effect"], {"sim_s": 12, "wall_s": 101})
            self.assertEqual(r["removal_reason"], "scheduled")
            self.assertEqual(r["dropped"], 1)

    def test_delay_drains_in_order_and_discards_on_close(self):
        p = FaultPolicy("message_delay", 0, 2, delay_s=3)
        p.arm(10)
        self.assertEqual(p.process("a", 10, 1), [])
        self.assertEqual(p.process("b", 12, 2), [])
        self.assertEqual(p.tick(13, 3), ["a", "b"])
        self.assertEqual(p.report()["delayed"], 1)
        q = FaultPolicy("message_delay", 0, 5, delay_s=3)
        q.arm(0)
        q.process("x", 0, 1)
        q.close(1, 2)
        self.assertEqual(q.report()["discarded"], 1)
        self.assertEqual(q.report()["removal_reason"], "cleanup")

    def test_missed_injection_clock_and_capacity(self):
        p = FaultPolicy("message_delay", 1, 2, delay_s=2, max_pending=1)
        p.arm(0)
        p.process("a", 1, 1)
        with self.assertRaises(FaultPolicyError):
            p.process("b", 1, 2)
        self.assertEqual(p.report()["overflow"], 1)
        with self.assertRaises(FaultPolicyError):
            p.tick(0, 3)
        q = FaultPolicy("gnss_loss", 1, 2)
        q.arm(0)
        q.tick(4, 1)
        self.assertIsNone(q.report()["first_effect"])


if __name__ == "__main__":
    unittest.main()
