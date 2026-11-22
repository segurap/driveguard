"""Offline decoder and motion classification tests; no ROS or GPU required."""
import sys
import importlib.util
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import struct
import unittest

spec = importlib.util.spec_from_file_location('audit_fault_velocity', Path(__file__).resolve().parents[1] / 'audit_fault_velocity.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class VelocityTests(unittest.TestCase):
    def packet(self, endian='<'):
        header = b'\x00\x01\x00\x00' if endian == '<' else b'\x00\x00\x00\x00'
        payload = header + struct.pack(endian+'iII', 256, 500_000_000, 10) + b'base_link\0'
        payload += b'\0' * (-len(payload) % 4)
        return payload + struct.pack(endian+'fff', -2.5, 0, .1)

    def test_endianness_alignment_and_signed_velocity(self):
        for endian in ('<','>'):
            value = module.decode_velocity(self.packet(endian))
            self.assertEqual(value['sim_s'], 256.5)
            self.assertEqual(value['speed_mps'], 2.5)
            self.assertEqual(value['longitudinal_mps'], -2.5)
            self.assertEqual(value['frame_id'], 'base_link')

    def test_wrong_layout_and_encapsulation_refused(self):
        with self.assertRaisesRegex(ValueError, 'layout'):
            module.decode_velocity(self.packet()+b'\0\0\0\0')
        with self.assertRaisesRegex(ValueError, 'CDR1'):
            module.decode_velocity(b'\x00\x07'+self.packet()[2:])

    def samples(self, speed):
        return [{'sim_s': 98+i*.05, 'speed_mps':speed,'longitudinal_mps':speed,'frame_id':'base_link'} for i in range(81)]

    def test_already_stopped_is_identified(self):
        result, selected = module.analyze(self.samples(0), 100, .1)
        self.assertTrue(result['already_below_threshold_pre_fault_1s'])
        self.assertTrue(result['pre_fault_1s_well_sampled'])
        self.assertGreater(len(selected), 1)

    def test_moving_sample_is_distinguished(self):
        result, _ = module.analyze(self.samples(3), 100, .1)
        self.assertFalse(result['already_below_threshold_pre_fault_1s'])
        self.assertIn('above', result['conclusion'])

    def test_sparse_pre_fault_data_is_not_called_stationary(self):
        samples = [s for s in self.samples(0) if s['sim_s'] < 99 or s['sim_s'] >= 100]
        result, _ = module.analyze(samples, 100, .1)
        self.assertFalse(result['already_below_threshold_pre_fault_1s'])
        self.assertIn('stale', result['conclusion'])

    def test_clock_reset_refused(self):
        samples = self.samples(0)
        samples[30]['sim_s'] = 1
        with self.assertRaisesRegex(ValueError, 'clock reset'):
            module.analyze(samples, 100, .1)


if __name__ == '__main__':
    unittest.main()
