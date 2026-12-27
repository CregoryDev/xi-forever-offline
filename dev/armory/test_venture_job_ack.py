"""A launcher may acknowledge the previous pair while the phone queues a new one."""
import tempfile
import threading
import unittest
import ventures_hub


class JobAck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.clock = 1000000
        self.hub = ventures_hub.Ventures(folder.name, threading.RLock(), now=lambda: self.clock)
        self.hub.roster("test", {"chars": [{"name": "Leader", "mates": [
            {"slot": 1, "name": "Buddy", "job": 1, "sjob": 3, "level": 22,
             "levels": {"1": 22, "3": 20, "4": 21}, "squadId": 21}]}]})

    def queue(self, main, sub):
        result = self.hub.setjob("test", {"char": "Leader", "slot": 1, "job": main, "sjob": sub})
        self.assertTrue(result.get("ok"), result)

    def poll(self):
        return self.hub.launcher("test")["jobs"]

    def test_previous_ack_cannot_clear_a_new_choice_in_the_same_second(self):
        self.queue(3, 1)
        first = self.poll()[0]["key"]
        self.queue(4, 3)
        self.hub.applied("test", [], [first])
        self.assertEqual([(j["job"], j["sjob"]) for j in self.poll()], [(4, 3)])
        self.hub.applied("test", [], [self.poll()[0]["key"]])
        self.assertEqual(self.poll(), [])

    def test_switch_back_with_an_earlier_request_in_flight(self):
        self.queue(3, 1)
        first = self.poll()[0]["key"]
        self.queue(1, 3)
        self.hub.applied("test", [], [first])
        self.assertEqual([(j["job"], j["sjob"]) for j in self.poll()], [(1, 3)])

    def test_old_unversioned_request_can_finish(self):
        self.hub.state["jobs"]["test"] = {"leader|1": {"char": "Leader", "slot": 1, "job": 4, "sjob": 3}}
        self.assertEqual(self.poll()[0]["key"], "leader|1")
        self.hub.applied("test", [], ["leader|1"])
        self.assertEqual(self.poll(), [])

    def test_claim_keeps_departure_job_and_new_main_sub_pair(self):
        self.queue(3, 1)
        old = self.poll()[0]["key"]
        result = self.hub.start("test", {"id":"v0000001", "char":"Leader", "slots":[1], "camp":"qufim", "hours":2})
        self.assertTrue(result.get("ok"), result)
        self.clock += 7201
        self.queue(1, 3)
        self.hub.applied("test", [], [old])
        report = self.hub.launcher("test")
        self.assertEqual(len(report["done"]), 1)
        self.assertEqual(report["done"][0]["mates"][0]["job"], 3)
        self.hub.applied("test", ["v0000001"], [old])
        self.assertEqual(self.hub.launcher("test")["done"], [])
        self.assertEqual([(j["job"], j["sjob"]) for j in self.poll()], [(1, 3)])


if __name__ == "__main__":
    unittest.main()
