"""Run: python -m unittest discover -s tests -v (with project requirements installed)."""
import unittest
from datetime import datetime, timezone, timedelta
from pydantic import ValidationError
from telemetry import Telemetry
from esp32_simulator import make_metrics
import random

def example(scenario='normal'):
    return dict(schema=1,message_id='test-1',device_id='ESP32-SIM-001',
        timestamp=datetime.now(timezone.utc).isoformat(),sequence=1,simulated=True,
        zone_id='zone-1',plot_id='plot-1',metrics=make_metrics(scenario,random.Random(10)))

class ContractTests(unittest.TestCase):
    def test_normal_warning_critical(self):
        for scenario in ('normal','warning','critical'):
            with self.subTest(scenario=scenario):
                msg=Telemetry.model_validate(example(scenario))
                self.assertTrue(msg.simulated)
                self.assertEqual(msg.metrics['mq135_raw'].unit,'ADC')
    def test_invalid_is_explicit_null(self):
        msg=Telemetry.model_validate(example('invalid'))
        self.assertIsNone(msg.metrics['air_temp_c'].value)
        self.assertEqual(msg.metrics['air_temp_c'].quality,'INVALID')
    def test_wrong_unit(self):
        obj=example();obj['metrics']['mq135_raw']['unit']='ppm'
        with self.assertRaises(ValidationError): Telemetry.model_validate(obj)
    def test_out_of_range(self):
        obj=example();obj['metrics']['rh_pct']['value']=110
        with self.assertRaises(ValidationError): Telemetry.model_validate(obj)
    def test_missing_field(self):
        obj=example();del obj['zone_id']
        with self.assertRaises(ValidationError): Telemetry.model_validate(obj)
    def test_old_timestamp(self):
        obj=example();obj['timestamp']=(datetime.now(timezone.utc)-timedelta(days=9)).isoformat()
        with self.assertRaises(ValidationError): Telemetry.model_validate(obj)
    def test_unknown_metric(self):
        obj=example();obj['metrics']['gas_ppm']={'value':400,'unit':'ppm','quality':'OK'}
        with self.assertRaises(ValidationError): Telemetry.model_validate(obj)
    def test_mismatched_quality(self):
        obj=example();obj['metrics']['air_temp_c']['quality']='INVALID'
        with self.assertRaises(ValidationError): Telemetry.model_validate(obj)

if __name__=='__main__': unittest.main()
