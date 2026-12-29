import unittest

import _paths  # noqa: F401
import resources


class RemoteConfigTest(unittest.TestCase):
    def test_validate_test_hosts(self):
        host = dict(name="build-1", ssh_target="probe.invalid", test_host=True)
        for flag in (True, False):
            resources.hosts_from_config({"resources": {"hosts": [dict(host, test_host=flag)]}})
        for hosts in ([host, host], [dict(host, test_host="false")], [dict(host, test_host=1)]):
            with self.subTest(hosts=hosts), self.assertRaises(resources.ConfigError):
                resources.hosts_from_config({"resources": {"hosts": hosts}})

    def test_validate_agent_cost(self):
        for key, value in (("per_agent_cores", 0), ("per_agent_mem_mb", -1),
                           ("per_agent_cores", True), ("per_agent_mem_mb", "512")):
            with self.subTest(key=key, value=value), self.assertRaises(resources.ConfigError):
                resources.per_job_from_config({"resources": {key: value}})
